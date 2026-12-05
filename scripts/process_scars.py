#!/usr/bin/env python3
"""
Processamento de cicatrizes de queimada (dNBR) via Google Earth Engine (Sentinel-2).

Modos de execução:
1. Modo fila (padrão para rotina diária no GitHub Actions):
   `python scripts/process_scars.py`
   Lê `data/fila_eventos.json`, processa eventos com status `pendente`,
   salva GeoJSONs em `site/data/cicatrizes/{id_evento}.geojson` e atualiza
   `site/data/catalogo.json`.

2. Modo de teste manual (incêndio histórico ou evento avulso):
   `python scripts/process_scars.py --lat -22.01 --lon -47.89 --date 2024-08-24`
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    import ee
except ImportError:
    ee = None  # type: ignore[assignment]

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None  # type: ignore[assignment]

try:
    from shapely.geometry import mapping, shape
    from shapely.ops import unary_union
    from shapely.validation import make_valid
except ImportError:
    mapping = None  # type: ignore[assignment]
    shape = None  # type: ignore[assignment]
    unary_union = None  # type: ignore[assignment]
    make_valid = None  # type: ignore[assignment]


SEVERITY_CLASSES: dict[int, dict[str, str]] = {
    1: {"label": "Baixa", "key": "baixa_ha", "faixa_dnbr": "0.20 a 0.27"},
    2: {"label": "Moderada-Baixa", "key": "moderada_baixa_ha", "faixa_dnbr": "0.27 a 0.44"},
    3: {"label": "Moderada-Alta", "key": "moderada_alta_ha", "faixa_dnbr": "0.44 a 0.66"},
    4: {"label": "Alta", "key": "alta_ha", "faixa_dnbr": ">= 0.66"},
}


# Caminhos principais relativos à raiz do repositório
ROOT_DIR = Path(__file__).resolve().parent.parent
BBOX_PATH = ROOT_DIR / "data" / "sao_carlos_bbox.json"
QUEUE_PATH = ROOT_DIR / "data" / "fila_eventos.json"
CATALOG_PATH = ROOT_DIR / "site" / "data" / "catalogo.json"
SCARS_DIR = ROOT_DIR / "site" / "data" / "cicatrizes"

S2_COLLECTION = "COPERNICUS/S2_SR_HARMONIZED"
S2_TOA_COLLECTION = "COPERNICUS/S2_HARMONIZED"
CS_PLUS_COLLECTION = "GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED"
SENTINEL2_MIN_DATE = date(2015, 7, 1)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%SZ",
)
logger = logging.getLogger("process_scars")


def utc_now_iso() -> str:
    """Retorna o timestamp atual em UTC no formato ISO-8601."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_today() -> date:
    """Retorna a data UTC atual."""
    return datetime.now(timezone.utc).date()


def load_json(path: Path, default: dict[str, Any] | None = None) -> dict[str, Any]:
    """Lê um arquivo JSON ou retorna um dicionário padrão caso não exista."""
    if not path.exists():
        if default is not None:
            return default
        raise FileNotFoundError(f"Arquivo não encontrado: {path}")
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def save_json(path: Path, data: dict[str, Any]) -> None:
    """Grava um dicionário em JSON formatado com UTF-8."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def classificar_severidade(dnbr_medio: float) -> str:
    """Classifica a severidade média da queimada segundo limiares USGS adaptados."""
    if dnbr_medio < 0.27:
        return "Baixa"
    if dnbr_medio < 0.44:
        return "Moderada-Baixa"
    if dnbr_medio < 0.66:
        return "Moderada-Alta"
    return "Alta"


def resolve_service_account_json(raw_value: str) -> tuple[str, dict[str, Any]]:
    """
    Resolve `GEE_PRIVATE_KEY_JSON` a partir de caminho de arquivo, JSON bruto
    ou conteúdo codificado em base64.
    """
    candidate = raw_value.strip()
    possible_path = Path(candidate)
    if not candidate.startswith("{") and possible_path.exists():
        key_text = possible_path.read_text(encoding="utf-8")
    elif candidate.startswith("{"):
        key_text = candidate
    else:
        try:
            decoded = base64.b64decode(candidate).decode("utf-8")
            key_text = decoded
        except Exception as exc:
            raise ValueError(
                "GEE_PRIVATE_KEY_JSON não é um caminho existente, JSON válido ou base64 válido."
            ) from exc

    key_dict = json.loads(key_text)
    return json.dumps(key_dict), key_dict


def init_gee() -> None:
    """Inicializa a autenticação com o Google Earth Engine via Service Account ou OAuth local."""
    if ee is None:
        raise RuntimeError(
            "Dependência 'earthengine-api' não instalada. Execute: pip install -r requirements.txt"
        )

    sa_email = (os.getenv("GEE_SERVICE_ACCOUNT") or "").strip()
    raw_key = (os.getenv("GEE_PRIVATE_KEY_JSON") or "").strip()
    project_id = (os.getenv("GEE_PROJECT_ID") or "").strip() or None

    if raw_key:
        key_str, key_dict = resolve_service_account_json(raw_key)
        if not sa_email:
            sa_email = str(key_dict.get("client_email") or "").strip()
        if not project_id:
            project_id = str(key_dict.get("project_id") or "").strip() or None
        if not sa_email:
            raise ValueError(
                "GEE_SERVICE_ACCOUNT não definido e campo 'client_email' ausente no JSON."
            )

        logger.info(
            "Inicializando Google Earth Engine com Service Account (%s)...",
            sa_email,
        )
        credentials = ee.ServiceAccountCredentials(sa_email, key_data=key_str)
        if project_id:
            ee.Initialize(credentials=credentials, project=project_id)
        else:
            ee.Initialize(credentials=credentials)
        return

    logger.info(
        "Variável GEE_PRIVATE_KEY_JSON não definida; tentando autenticação local padrão do Earth Engine..."
    )
    if project_id:
        ee.Initialize(project=project_id)
    else:
        ee.Initialize()


def build_clear_mask(img: Any, is_toa: bool = False) -> Any:
    """
    Constrói máscara binária de pixel limpo (1 = limpo, 0 = nuvem/sombra/inválido).

    Usa Cloud Score+ (`cs_cdf >= 0.60`) como fonte principal e faz fallback
    pixel a pixel para `SCL` (no L2A) ou `QA60` (no L1C TOA) quando `cs_cdf`
    não estiver disponível.
    Observação: no L2A, a classe `SCL == 2` (feições escuras) é mantida como
    válida, pois cicatrizes recentes de carvão frequentemente recebem classe 2.
    """
    cs_cdf = img.select("cs_cdf")
    has_cs = cs_cdf.unmask(-1).gte(0)
    cs_clear = cs_cdf.unmask(-1).gte(0.60)

    if is_toa:
        qa60 = img.select("QA60")
        fallback_clear = qa60.bitwiseAnd(1 << 10).eq(0).And(qa60.bitwiseAnd(1 << 11).eq(0))
    else:
        scl = img.select("SCL")
        # Exclui: 0 (sem dado), 1 (saturado/defeituoso), 3 (sombra de nuvem),
        # 8 (nuvem média), 9 (nuvem alta), 10 (cirrus fino)
        fallback_clear = (
            scl.neq(0)
            .And(scl.neq(1))
            .And(scl.neq(3))
            .And(scl.neq(8))
            .And(scl.neq(9))
            .And(scl.neq(10))
        )

    valid_bands = img.select("B8").mask().And(img.select("B12").mask())
    clear_pixel = fallback_clear.where(has_cs, cs_clear)
    return clear_pixel.And(valid_bands).rename("clear")


def apply_clear_mask(img: Any, is_toa: bool = False) -> Any:
    """Aplica a máscara de pixel limpo sobre uma imagem Sentinel-2."""
    return img.updateMask(build_clear_mask(img, is_toa=is_toa))


def get_linked_s2_collection(
    aoi: Any,
    start_date: str,
    end_date_excl: str,
    collection_id: str = S2_COLLECTION,
) -> Any:
    """Retorna a coleção Sentinel-2 (L2A ou L1C) vinculada ao Cloud Score+."""
    s2 = (
        ee.ImageCollection(collection_id)
        .filterBounds(aoi)
        .filterDate(start_date, end_date_excl)
    )
    cs_plus = (
        ee.ImageCollection(CS_PLUS_COLLECTION)
        .filterBounds(aoi)
        .filterDate(start_date, end_date_excl)
    )
    return s2.linkCollection(cs_plus, ["cs_cdf"])


def list_unique_dates(collection: Any) -> list[str]:
    """Extrai e ordena cronologicamente as datas únicas (`YYYY-MM-DD`) de uma coleção."""
    timestamps = collection.aggregate_array("system:time_start").getInfo() or []
    dates = sorted(
        {
            datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
            for ts in timestamps
        }
    )
    return dates


def select_first_clean_post_image(
    aoi: Any,
    data_foco: date,
    post_days: int,
    max_cloud_pct: float,
    collection_id: str = S2_COLLECTION,
    is_toa: bool = False,
) -> tuple[Any | None, str | None, float | None]:
    """
    Procura a primeira data pós-fogo entre D+1 e D+post_days com < max_cloud_pct de nuvens
    sobre o buffer de 3 km.

    Agrupa cenas por data (`YYYY-MM-DD`) para lidar corretamente com fronteiras de
    órbitas/tiles MGRS sobre São Carlos.
    """
    post_start = (data_foco + timedelta(days=1)).isoformat()
    post_end_excl = (data_foco + timedelta(days=post_days + 1)).isoformat()

    post_col = get_linked_s2_collection(aoi, post_start, post_end_excl, collection_id=collection_id)
    candidate_dates = list_unique_dates(post_col)
    if not candidate_dates:
        logger.info(
            "Nenhuma cena %s encontrada na janela pós-fogo (%s a %s).",
            "L1C" if is_toa else "Sentinel-2 L2A",
            post_start,
            (data_foco + timedelta(days=post_days)).isoformat(),
        )
        return None, None, None

    logger.info(
        "Datas candidatas pós-fogo encontradas (%d): %s",
        len(candidate_dates),
        ", ".join(candidate_dates),
    )

    for cand_date_str in candidate_dates:
        cand_start = cand_date_str
        cand_end_excl = (date.fromisoformat(cand_date_str) + timedelta(days=1)).isoformat()
        daily_col = post_col.filterDate(cand_start, cand_end_excl)

        # Cobertura limpa diária no buffer (unindo tiles da mesma data)
        clear_mosaic = daily_col.map(lambda im: build_clear_mask(im, is_toa=is_toa)).max().unmask(0)
        stats = clear_mosaic.reduceRegion(
            reducer=ee.Reducer.mean(),
            geometry=aoi,
            scale=20,
            maxPixels=1e7,
            bestEffort=True,
        ).getInfo()

        clear_fraction = float(stats.get("clear") or 0.0)
        cloud_pct = round(max(0.0, min(100.0, (1.0 - clear_fraction) * 100.0)), 2)
        logger.info(
            "  -> Data %s: %.2f%% de nuvens/máscara sobre o buffer de 3 km.",
            cand_date_str,
            cloud_pct,
        )

        if cloud_pct < max_cloud_pct:
            post_img = daily_col.map(lambda im: apply_clear_mask(im, is_toa=is_toa)).median()
            return post_img, cand_date_str, cloud_pct

    return None, None, None


def clean_geometry_with_shapely(geojson_geom: dict[str, Any]) -> dict[str, Any]:
    """Valida e normaliza a geometria GeoJSON usando Shapely quando disponível."""
    if shape is None or mapping is None:
        return geojson_geom
    geom = shape(geojson_geom)
    if not geom.is_valid and make_valid is not None:
        geom = make_valid(geom)
    return mapping(geom)


def dissolve_severity_features(raw_fc: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """
    Agrupa e dissolve os polígonos vetorizados por `classe_severidade` (1 a 4).

    Retorna um dicionário `{classe: geojson_geometry}` com uma geometria limpa
    (`Polygon` ou `MultiPolygon`) por classe presente na cicatriz.
    """
    grouped: dict[int, list[Any]] = {}
    for feat in raw_fc.get("features") or []:
        props = feat.get("properties") or {}
        raw_cls = props.get("classe_severidade")
        geom_raw = feat.get("geometry")
        if raw_cls is None or not geom_raw:
            continue
        try:
            cls_id = int(raw_cls)
        except (TypeError, ValueError):
            continue
        if cls_id not in SEVERITY_CLASSES:
            continue

        if shape is not None:
            g = shape(geom_raw)
            if not g.is_valid and make_valid is not None:
                g = make_valid(g)
            if not g.is_empty:
                grouped.setdefault(cls_id, []).append(g)
        else:
            grouped.setdefault(cls_id, []).append(geom_raw)

    dissolved: dict[int, dict[str, Any]] = {}
    for cls_id, geoms in sorted(grouped.items()):
        if not geoms:
            continue
        if unary_union is not None and mapping is not None:
            merged = unary_union(geoms)
            if not merged.is_valid and make_valid is not None:
                merged = make_valid(merged)
            if not merged.is_empty:
                dissolved[cls_id] = mapping(merged)
        else:
            dissolved[cls_id] = geoms[0]
    return dissolved


def process_single_event(
    *,
    id_evento: str,
    lat: float,
    lon: float,
    data_foco_str: str,
    satelite_foco: str,
    buffer_m: int = 3000,
    pre_days: int = 30,
    post_days: int = 20,
    expire_days: int = 25,
    max_cloud_pct: float = 20.0,
    dnbr_threshold: float = 0.20,
    min_area_ha: float = 0.5,
    min_ndvi_pre: float = 0.20,
    max_nbr_pos: float = 0.15,
    max_nir_pos: float = 0.18,
    max_dist_m: int = 1000,
    output_path: Path | None = None,
    municipio: str = "São Carlos",
    uf: str = "SP",
    cod_ibge: int = 3548906,
) -> dict[str, Any]:
    """
    Executa o pipeline completo no GEE para um único evento de foco de calor.

    Retorna dicionário com o resultado (`status`, `data_imagem_pos`, `area_ha`,
    `dnbr_medio`, `dnbr_max`, `severidade`, `nuvens_pos_pct`, `geojson_path`,
    `observacao`).
    """
    data_foco = date.fromisoformat(data_foco_str)
    if data_foco < SENTINEL2_MIN_DATE:
        obs = "Anterior ao início operacional do Sentinel-2 (jul/2015)."
        logger.info("%s: %s", id_evento, obs)
        return {
            "status": "expirado",
            "data_imagem_pos": None,
            "area_ha": None,
            "dnbr_medio": None,
            "dnbr_max": None,
            "severidade": None,
            "nuvens_pos_pct": None,
            "geojson_path": None,
            "observacao": obs,
        }

    focus_point = ee.Geometry.Point([lon, lat])
    aoi = focus_point.buffer(buffer_m)

    logger.info(
        "Processando evento %s | data_foco=%s | coord=(%.5f, %.5f) | buffer=%dm",
        id_evento,
        data_foco_str,
        lat,
        lon,
        buffer_m,
    )

    # 1. Buscar imagem pós-fogo (D+1 a D+20) e mosaico pré-fogo em L2A; se ausente
    #    (anos iniciais 2015–2018 no Brasil), fazer fallback automático para L1C (S2_HARMONIZED)
    used_toa = False
    post_img, post_date_str, cloud_pct = select_first_clean_post_image(
        aoi=aoi,
        data_foco=data_foco,
        post_days=post_days,
        max_cloud_pct=max_cloud_pct,
        collection_id=S2_COLLECTION,
        is_toa=False,
    )

    pre_start = (data_foco - timedelta(days=pre_days)).isoformat()
    pre_end_excl = data_foco.isoformat()
    pre_col = None
    pre_count = 0

    if post_img is not None:
        pre_col = get_linked_s2_collection(aoi, pre_start, pre_end_excl, collection_id=S2_COLLECTION)
        pre_count = int(pre_col.size().getInfo() or 0)

    if post_img is None or pre_count == 0:
        logger.info(
            "%s: cobertura L2A insuficiente; tentando fallback L1C (%s + Cloud Score+)...",
            id_evento,
            S2_TOA_COLLECTION,
        )
        toa_post_img, toa_post_date, toa_cloud_pct = select_first_clean_post_image(
            aoi=aoi,
            data_foco=data_foco,
            post_days=post_days,
            max_cloud_pct=max_cloud_pct,
            collection_id=S2_TOA_COLLECTION,
            is_toa=True,
        )
        if toa_post_img is not None:
            toa_pre_col = get_linked_s2_collection(
                aoi, pre_start, pre_end_excl, collection_id=S2_TOA_COLLECTION
            )
            toa_pre_count = int(toa_pre_col.size().getInfo() or 0)
            if toa_pre_count == 0:
                wide_pre_start = (data_foco - timedelta(days=max(pre_days, 45))).isoformat()
                toa_pre_col = get_linked_s2_collection(
                    aoi, wide_pre_start, pre_end_excl, collection_id=S2_TOA_COLLECTION
                )
                toa_pre_count = int(toa_pre_col.size().getInfo() or 0)
                if toa_pre_count > 0:
                    pre_start = wide_pre_start
            if toa_pre_count > 0:
                used_toa = True
                post_img = toa_post_img
                post_date_str = toa_post_date
                cloud_pct = toa_cloud_pct
                pre_col = toa_pre_col
                pre_count = toa_pre_count
            elif post_img is None:
                post_img = None

    if post_img is None or post_date_str is None or pre_col is None or pre_count == 0:
        days_since = (utc_today() - data_foco).days
        reason = (
            f"sem imagem Sentinel-2 limpa (< {max_cloud_pct:.0f}% nuvens) na janela D+1..D+{post_days}"
            if post_img is None
            else f"sem imagem Sentinel-2 pré-fogo disponível entre {pre_start} e {pre_end_excl}"
        )
        if days_since > expire_days:
            obs = f"Expirado após {days_since} dias ({reason})."
            logger.warning("%s: %s", id_evento, obs)
            return {
                "status": "expirado",
                "data_imagem_pos": None,
                "area_ha": None,
                "dnbr_medio": None,
                "dnbr_max": None,
                "severidade": None,
                "nuvens_pos_pct": cloud_pct,
                "geojson_path": None,
                "observacao": obs,
            }

        obs = f"Aguardando Sentinel-2: {reason} ({days_since} dia(s) desde o foco)."
        logger.info("%s: %s", id_evento, obs)
        return {
            "status": "pendente",
            "data_imagem_pos": None,
            "area_ha": None,
            "dnbr_medio": None,
            "dnbr_max": None,
            "severidade": None,
            "nuvens_pos_pct": cloud_pct,
            "geojson_path": None,
            "observacao": obs,
        }

    colecao_label = "S2_HARMONIZED (L1C)" if used_toa else "S2_SR_HARMONIZED (L2A)"
    logger.info(
        "Mosaico pré-fogo (%s a D-1) [%s]: %d cena(s) encontrada(s).",
        pre_start,
        colecao_label,
        pre_count,
    )
    pre_img = pre_col.map(lambda im: apply_clear_mask(im, is_toa=used_toa)).median()

    # 3. Cálculo espectral anti-falso positivo (dNBR + NDVI pré-fogo + escurecimento NIR + máscara de água)
    nbr_pre = pre_img.normalizedDifference(["B8", "B12"]).rename("NBR")
    nbr_pos = post_img.normalizedDifference(["B8", "B12"]).rename("NBR_pos")
    dnbr = nbr_pre.subtract(nbr_pos).rename("dNBR")

    ndvi_pre = pre_img.normalizedDifference(["B8", "B4"]).rename("NDVI_pre")
    ndvi_pos = post_img.normalizedDifference(["B8", "B4"]).rename("NDVI_pos")
    dndvi = ndvi_pre.subtract(ndvi_pos).rename("dNDVI")

    ndwi_pre = pre_img.normalizedDifference(["B3", "B8"]).rename("NDWI_pre")
    ndwi_pos = post_img.normalizedDifference(["B3", "B8"]).rename("NDWI_pos")
    not_water = ndwi_pre.lt(0.10).And(ndwi_pos.lt(0.10))

    # Reflectância escalada por 10000; em L1C TOA compensa-se leve espalhamento atmosférico no NIR
    b8_pre_refl = pre_img.select("B8").divide(10000.0).rename("NIR_pre")
    b8_pos_refl = post_img.select("B8").divide(10000.0).rename("NIR_pos")
    effective_max_nir_pos = (max_nir_pos + 0.02) if used_toa else max_nir_pos

    # 4. Máscara combinada: dNBR + vegetação pré-fogo + queda de NDVI + NBR pós baixo + escurecimento NIR + sem água
    scar_binary = (
        dnbr.gt(dnbr_threshold)
        .And(ndvi_pre.gt(min_ndvi_pre))
        .And(dndvi.gt(0.05))
        .And(nbr_pos.lt(max_nbr_pos))
        .And(b8_pos_refl.lt(effective_max_nir_pos))
        .And(b8_pos_refl.lt(b8_pre_refl.multiply(0.90)))
        .And(not_water)
        .unmask(0)
    )
    smoothed = scar_binary.focal_mode(radius=1, kernelType="square", units="pixels").selfMask()
    min_pixels = max(1, int(min_area_ha * 10000.0 / 400.0))
    connected_ok = smoothed.connectedPixelCount(maxSize=128, eightConnected=True).gte(
        min_pixels
    )
    scar_clean = smoothed.updateMask(connected_ok)

    # 5. Vetorização em escala 20 m (EPSG:4326) + filtro de área mínima e proximidade ao foco
    vectors = scar_clean.reduceToVectors(
        geometry=aoi,
        crs="EPSG:4326",
        scale=20,
        geometryType="polygon",
        eightConnected=True,
        labelProperty="cicatriz",
        maxPixels=1e8,
    )

    vectors_area = vectors.map(
        lambda feat: feat.set(
            {
                "area_ha": feat.geometry().area(maxError=1).divide(10000.0),
                "dist_foco_m": feat.geometry().distance(focus_point, maxError=10),
            }
        )
    ).filter(ee.Filter.gte("area_ha", min_area_ha))

    count_area = int(vectors_area.size().getInfo() or 0)
    vectors_filtered = vectors_area.filter(ee.Filter.lte("dist_foco_m", max_dist_m))
    num_poligonos = int(vectors_filtered.size().getInfo() or 0)

    if num_poligonos == 0:
        if count_area > 0:
            obs = (
                f"Imagem limpa de {post_date_str} ({cloud_pct:.1f}% nuvens): "
                f"{count_area} polígono(s) >= {min_area_ha:.2f} ha encontrado(s), mas todos "
                f"a mais de {max_dist_m} m do foco (descartados como provável falso positivo)."
            )
        else:
            obs = (
                f"Imagem limpa de {post_date_str} ({cloud_pct:.1f}% nuvens) analisada, "
                f"mas nenhuma cicatriz >= {min_area_ha:.2f} ha passou nos filtros espectrais "
                f"(dNBR>{dnbr_threshold:.2f}, NDVI_pre>{min_ndvi_pre:.2f}, "
                f"NBR_pos<{max_nbr_pos:.2f}, NIR_pos<{effective_max_nir_pos:.2f} [{colecao_label}])."
            )
        logger.info("%s: %s", id_evento, obs)
        return {
            "status": "sem_cicatriz_detectada",
            "data_imagem_pos": post_date_str,
            "area_ha": 0.0,
            "dnbr_medio": None,
            "dnbr_max": None,
            "severidade": None,
            "nuvens_pos_pct": cloud_pct,
            "geojson_path": None,
            "observacao": obs,
        }

    # 6. Dissolver polígonos válidos do evento e calcular métricas exatas
    dissolved_geom = vectors_filtered.geometry().dissolve(maxError=1)
    area_ha = round(float(dissolved_geom.area(maxError=1).divide(10000.0).getInfo() or 0.0), 2)

    metrics_img = ee.Image.cat(
        [
            dnbr.rename("dNBR"),
            ndvi_pre.rename("NDVI_pre"),
            nbr_pos.rename("NBR_pos"),
            b8_pos_refl.rename("NIR_pos"),
        ]
    )
    dnbr_stats = (
        metrics_img.reduceRegion(
            reducer=ee.Reducer.mean().combine(ee.Reducer.max(), sharedInputs=True),
            geometry=dissolved_geom,
            scale=20,
            maxPixels=1e8,
            bestEffort=True,
        ).getInfo()
        or {}
    )
    dnbr_medio = round(float(dnbr_stats.get("dNBR_mean") or 0.0), 4)
    dnbr_max = round(float(dnbr_stats.get("dNBR_max") or dnbr_medio), 4)
    ndvi_pre_medio = round(float(dnbr_stats.get("NDVI_pre_mean") or 0.0), 4)
    nbr_pos_medio = round(float(dnbr_stats.get("NBR_pos_mean") or 0.0), 4)
    nir_pos_medio = round(float(dnbr_stats.get("NIR_pos_mean") or 0.0), 4)
    severidade = classificar_severidade(dnbr_medio)

    geom_dict = clean_geometry_with_shapely(dissolved_geom.getInfo())

    # 7. Mapear intensidade interna (4 classes USGS de dNBR) dentro da cicatriz validada
    severity_raw = (
        ee.Image(1)
        .where(dnbr.gte(0.27), 2)
        .where(dnbr.gte(0.44), 3)
        .where(dnbr.gte(0.66), 4)
        .updateMask(scar_clean)
    )
    severity_img = (
        severity_raw.focal_mode(radius=1, kernelType="square", units="pixels")
        .updateMask(scar_clean)
        .clip(dissolved_geom)
        .toInt()
        .rename("classe_severidade")
    )

    area_by_class_info = (
        ee.Image.pixelArea()
        .divide(10000.0)
        .addBands(severity_img)
        .reduceRegion(
            reducer=ee.Reducer.sum().group(groupField=1, groupName="classe_severidade"),
            geometry=dissolved_geom,
            scale=20,
            maxPixels=1e8,
            bestEffort=True,
        )
        .getInfo()
        or {}
    )
    area_by_cls: dict[int, float] = {}
    for grp in area_by_class_info.get("groups") or []:
        try:
            c_id = int(grp["classe_severidade"])
            area_by_cls[c_id] = round(float(grp.get("sum") or 0.0), 2)
        except (KeyError, TypeError, ValueError):
            continue

    sev_vectors = severity_img.reduceToVectors(
        geometry=dissolved_geom,
        crs="EPSG:4326",
        scale=20,
        geometryType="polygon",
        eightConnected=True,
        labelProperty="classe_severidade",
        maxPixels=1e8,
    )
    dissolved_by_cls = dissolve_severity_features(sev_vectors.getInfo() or {})

    severidade_classes: dict[str, float] = {
        meta["key"]: round(area_by_cls.get(cls_id, 0.0), 2)
        for cls_id, meta in SEVERITY_CLASSES.items()
    }

    target_geojson = output_path or (SCARS_DIR / f"{id_evento}.geojson")
    try:
        rel_geojson_path = target_geojson.relative_to(ROOT_DIR / "site").as_posix()
    except ValueError:
        rel_geojson_path = str(target_geojson)

    base_props = {
        "id_evento": id_evento,
        "data_foco": data_foco_str,
        "data_imagem_pos": post_date_str,
        "area_ha": area_ha,
        "dnbr_medio": dnbr_medio,
        "dnbr_max": dnbr_max,
        "ndvi_pre_medio": ndvi_pre_medio,
        "nbr_pos_medio": nbr_pos_medio,
        "nir_pos_medio": nir_pos_medio,
        "severidade": severidade,
        "num_poligonos": num_poligonos,
        "nuvens_pos_pct": cloud_pct,
        "limiar_dnbr": dnbr_threshold,
        "colecao_sentinel": colecao_label,
        "satelite_foco": satelite_foco,
        "municipio": municipio,
        "uf": uf,
        "cod_ibge": cod_ibge,
    }

    features: list[dict[str, Any]] = []
    for cls_id in sorted(dissolved_by_cls.keys()):
        cls_meta = SEVERITY_CLASSES[cls_id]
        cls_area = area_by_cls.get(cls_id, 0.0)
        if cls_area <= 0.0 and len(dissolved_by_cls) == 1:
            cls_area = area_ha
        pct_area = round((cls_area / area_ha) * 100.0, 1) if area_ha > 0 else 0.0
        features.append(
            {
                "type": "Feature",
                "properties": {
                    **base_props,
                    "classe_severidade": cls_id,
                    "severidade_classe": cls_meta["label"],
                    "faixa_dnbr": cls_meta["faixa_dnbr"],
                    "area_classe_ha": round(cls_area, 2),
                    "pct_area_cicatriz": pct_area,
                },
                "geometry": dissolved_by_cls[cls_id],
            }
        )

    if not features:
        fallback_cls = 4 if dnbr_medio >= 0.66 else (3 if dnbr_medio >= 0.44 else (2 if dnbr_medio >= 0.27 else 1))
        cls_meta = SEVERITY_CLASSES[fallback_cls]
        severidade_classes = {meta["key"]: 0.0 for meta in SEVERITY_CLASSES.values()}
        severidade_classes[cls_meta["key"]] = area_ha
        features.append(
            {
                "type": "Feature",
                "properties": {
                    **base_props,
                    "classe_severidade": fallback_cls,
                    "severidade_classe": cls_meta["label"],
                    "faixa_dnbr": cls_meta["faixa_dnbr"],
                    "area_classe_ha": area_ha,
                    "pct_area_cicatriz": 100.0,
                },
                "geometry": geom_dict,
            }
        )

    feature_collection = {
        "type": "FeatureCollection",
        "name": id_evento,
        "features": features,
    }
    save_json(target_geojson, feature_collection)

    logger.info(
        "Cicatriz vetorizada %s -> arquivo=%s | area=%.2f ha | dNBR_medio=%.4f (%s) | classes=%s | img=%s | col=%s",
        id_evento,
        target_geojson,
        area_ha,
        dnbr_medio,
        severidade,
        len(features),
        post_date_str,
        colecao_label,
    )

    return {
        "status": "processado",
        "data_imagem_pos": post_date_str,
        "area_ha": area_ha,
        "dnbr_medio": dnbr_medio,
        "dnbr_max": dnbr_max,
        "severidade": severidade,
        "severidade_classes": severidade_classes,
        "nuvens_pos_pct": cloud_pct,
        "num_poligonos": num_poligonos,
        "geojson_path": rel_geojson_path,
        "observacao": (
            f"Cicatriz mapeada com {colecao_label} de {post_date_str} "
            f"({cloud_pct:.1f}% nuvens no buffer)."
        ),
    }


def build_catalog(
    queue_data: dict[str, Any],
    bbox_meta: dict[str, Any],
    existing_catalog: dict[str, Any] | None = None,
    extra_scar_entry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Reconstrói `site/data/catalogo.json` a partir da fila de eventos."""
    scars_by_id: dict[str, dict[str, Any]] = {}

    if existing_catalog:
        for item in existing_catalog.get("cicatrizes", []):
            ev_id = item.get("id_evento")
            if ev_id:
                scars_by_id[ev_id] = item

    pendentes: list[dict[str, Any]] = []
    for ev in queue_data.get("eventos", []):
        ev_id = ev["id_evento"]
        status = ev.get("status")
        if status == "processado":
            scars_by_id[ev_id] = {
                "id_evento": ev_id,
                "data_foco": ev["data_foco"],
                "data_imagem_pos": ev.get("data_imagem_pos"),
                "lat": ev["lat"],
                "lon": ev["lon"],
                "area_ha": ev.get("area_ha", 0.0),
                "dnbr_medio": ev.get("dnbr_medio", 0.0),
                "dnbr_max": ev.get("dnbr_max"),
                "severidade": ev.get("severidade")
                or classificar_severidade(float(ev.get("dnbr_medio") or 0.0)),
                "severidade_classes": ev.get("severidade_classes"),
                "satelite_foco": ev.get("satelite_foco", ""),
                "num_focos": ev.get("num_focos", 1),
                "nuvens_pos_pct": ev.get("nuvens_pos_pct"),
                "geojson_path": ev.get("geojson_path") or f"data/cicatrizes/{ev_id}.geojson",
                "municipio": bbox_meta.get("municipio", "São Carlos"),
                "uf": bbox_meta.get("uf", "SP"),
                "cod_ibge": bbox_meta.get("cod_ibge", 3548906),
            }
        elif status == "pendente":
            pendentes.append(
                {
                    "id_evento": ev_id,
                    "data_foco": ev["data_foco"],
                    "hora_foco_utc": ev.get("hora_foco_utc"),
                    "lat": ev["lat"],
                    "lon": ev["lon"],
                    "num_focos": ev.get("num_focos", 1),
                    "satelite_foco": ev.get("satelite_foco", ""),
                    "frp_max_mw": ev.get("frp_max_mw"),
                    "confianca": ev.get("confianca"),
                    "status": "pendente",
                    "observacao": ev.get("observacao", "Aguardando imagem Sentinel-2 limpa pós-fogo."),
                }
            )
        elif ev_id in scars_by_id and status in ("sem_cicatriz_detectada", "expirado"):
            scars_by_id.pop(ev_id, None)

    if extra_scar_entry:
        scars_by_id[extra_scar_entry["id_evento"]] = extra_scar_entry

    cicatrizes = sorted(
        scars_by_id.values(),
        key=lambda c: (c.get("data_foco", ""), c.get("id_evento", "")),
        reverse=True,
    )
    pendentes.sort(
        key=lambda p: (p.get("data_foco", ""), p.get("id_evento", "")),
        reverse=True,
    )
    area_total = round(sum(float(c.get("area_ha") or 0.0) for c in cicatrizes), 2)

    return {
        "atualizado_em": utc_now_iso(),
        "municipio": bbox_meta.get("municipio", "São Carlos"),
        "uf": bbox_meta.get("uf", "SP"),
        "cod_ibge": bbox_meta.get("cod_ibge", 3548906),
        "resumo": {
            "total_cicatrizes": len(cicatrizes),
            "area_total_ha": area_total,
            "focos_pendentes": len(pendentes),
        },
        "cicatrizes": cicatrizes,
        "pendentes": pendentes,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Configura os argumentos de linha de comando."""
    parser = argparse.ArgumentParser(
        description=(
            "Processa cicatrizes de queimada (dNBR / Sentinel-2) via Google Earth Engine "
            "para eventos pendentes ou para um teste manual histórico."
        )
    )
    parser.add_argument(
        "--lat",
        type=float,
        default=None,
        help="Latitude do foco para modo de teste manual (ex: -22.01).",
    )
    parser.add_argument(
        "--lon",
        type=float,
        default=None,
        help="Longitude do foco para modo de teste manual (ex: -47.89).",
    )
    parser.add_argument(
        "--date",
        type=str,
        default=None,
        help="Data do foco no formato YYYY-MM-DD para teste manual (ex: 2024-08-24).",
    )
    parser.add_argument(
        "--event-id",
        type=str,
        default=None,
        help="Processa apenas um id_evento específico da fila (opcional).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Caminho de saída do GeoJSON no modo manual (padrão: site/data/cicatrizes/TESTE-YYYYMMDD.geojson).",
    )
    parser.add_argument(
        "--save-to-catalog",
        action="store_true",
        help="No modo manual, também inclui o resultado em site/data/catalogo.json.",
    )
    parser.add_argument(
        "--dnbr-threshold",
        type=float,
        default=0.20,
        help="Limiar mínimo de dNBR para classificar cicatriz (padrão: 0.20).",
    )
    parser.add_argument(
        "--buffer-m",
        type=int,
        default=3000,
        help="Raio do buffer em metros ao redor do foco (padrão: 3000).",
    )
    parser.add_argument(
        "--min-area-ha",
        type=float,
        default=0.5,
        help="Área mínima em hectares para filtrar ruídos (padrão: 0.5).",
    )
    parser.add_argument(
        "--min-ndvi-pre",
        type=float,
        default=0.20,
        help="NDVI mínimo pré-fogo para exigir cobertura vegetal antes da queima (padrão: 0.20).",
    )
    parser.add_argument(
        "--max-nbr-pos",
        type=float,
        default=0.15,
        help="NBR máximo pós-fogo permitido para confirmar cicatriz (padrão: 0.15).",
    )
    parser.add_argument(
        "--max-nir-pos",
        type=float,
        default=0.18,
        help="Reflectância máxima no NIR (B8) pós-fogo para separar carvão de palhada/solo (padrão: 0.18).",
    )
    parser.add_argument(
        "--max-dist-m",
        type=int,
        default=1000,
        help="Distância máxima em metros da borda do polígono até o foco (padrão: 1000).",
    )
    parser.add_argument(
        "--max-cloud-pct",
        type=float,
        default=20.0,
        help="Percentual máximo de nuvens permitido no buffer pós-fogo (padrão: 20.0).",
    )
    parser.add_argument(
        "--pre-days",
        type=int,
        default=30,
        help="Dias da janela pré-fogo para mosaico mediano (padrão: 30).",
    )
    parser.add_argument(
        "--post-days",
        type=int,
        default=20,
        help="Dias máximos pós-fogo para buscar imagem limpa (padrão: 20).",
    )
    parser.add_argument(
        "--expire-days",
        type=int,
        default=25,
        help="Dias após o foco para marcar evento sem imagem limpa como expirado (padrão: 25).",
    )
    parser.add_argument(
        "--max-events",
        type=int,
        default=0,
        help="Limite máximo de eventos pendentes por execução (0 = todos).",
    )
    parser.add_argument(
        "--reprocess-processed",
        action="store_true",
        help="Reprocessa eventos já marcados como 'processado' (ex: para atualizar classes de severidade).",
    )
    return parser.parse_args(argv)


def run_manual_mode(args: argparse.Namespace, bbox_meta: dict[str, Any]) -> int:
    """Executa o algoritmo em um ponto e data históricos via CLI."""
    if args.lat is None or args.lon is None or not args.date:
        logger.error("Modo manual requer --lat, --lon e --date simultaneamente.")
        return 1

    try:
        datetime.strptime(args.date, "%Y-%m-%d")
    except ValueError:
        logger.error("Formato inválido para --date: '%s'. Use YYYY-MM-DD.", args.date)
        return 1

    init_gee()

    date_compact = args.date.replace("-", "")
    event_id = args.event_id or f"TESTE-{date_compact}"
    output_path = args.output or (SCARS_DIR / f"{event_id}.geojson")

    result = process_single_event(
        id_evento=event_id,
        lat=args.lat,
        lon=args.lon,
        data_foco_str=args.date,
        satelite_foco="Teste Manual CLI",
        buffer_m=args.buffer_m,
        pre_days=args.pre_days,
        post_days=args.post_days,
        expire_days=args.expire_days,
        max_cloud_pct=args.max_cloud_pct,
        dnbr_threshold=args.dnbr_threshold,
        min_area_ha=args.min_area_ha,
        min_ndvi_pre=args.min_ndvi_pre,
        max_nbr_pos=args.max_nbr_pos,
        max_nir_pos=args.max_nir_pos,
        max_dist_m=args.max_dist_m,
        output_path=output_path,
        municipio=bbox_meta.get("municipio", "São Carlos"),
        uf=bbox_meta.get("uf", "SP"),
        cod_ibge=int(bbox_meta.get("cod_ibge", 3548906)),
    )

    logger.info("Resultado do teste manual: %s", json.dumps(result, ensure_ascii=False))

    if args.save_to_catalog and result["status"] == "processado":
        queue_data = load_json(
            QUEUE_PATH,
            default={
                "atualizado_em": None,
                "municipio": bbox_meta.get("municipio", "São Carlos"),
                "uf": bbox_meta.get("uf", "SP"),
                "cod_ibge": bbox_meta.get("cod_ibge", 3548906),
                "eventos": [],
            },
        )
        existing_catalog = load_json(CATALOG_PATH, default={})
        extra_entry = {
            "id_evento": event_id,
            "data_foco": args.date,
            "data_imagem_pos": result["data_imagem_pos"],
            "lat": args.lat,
            "lon": args.lon,
            "area_ha": result["area_ha"],
            "dnbr_medio": result["dnbr_medio"],
            "dnbr_max": result["dnbr_max"],
            "severidade": result["severidade"],
            "severidade_classes": result.get("severidade_classes"),
            "satelite_foco": "Teste Manual CLI",
            "num_focos": 1,
            "nuvens_pos_pct": result["nuvens_pos_pct"],
            "geojson_path": result["geojson_path"],
            "municipio": bbox_meta.get("municipio", "São Carlos"),
            "uf": bbox_meta.get("uf", "SP"),
            "cod_ibge": bbox_meta.get("cod_ibge", 3548906),
        }
        catalog = build_catalog(
            queue_data=queue_data,
            bbox_meta=bbox_meta,
            existing_catalog=existing_catalog,
            extra_scar_entry=extra_entry,
        )
        save_json(CATALOG_PATH, catalog)
        logger.info("Resultado salvo no catálogo: %s", CATALOG_PATH)

    return 0


def run_queue_mode(args: argparse.Namespace, bbox_meta: dict[str, Any]) -> int:
    """Processa todos os eventos pendentes em `data/fila_eventos.json`."""
    queue_data = load_json(
        QUEUE_PATH,
        default={
            "atualizado_em": None,
            "municipio": bbox_meta.get("municipio", "São Carlos"),
            "uf": bbox_meta.get("uf", "SP"),
            "cod_ibge": bbox_meta.get("cod_ibge", 3548906),
            "eventos": [],
        },
    )
    existing_catalog = load_json(CATALOG_PATH, default={})

    target_status = "processado" if args.reprocess_processed else "pendente"
    eventos = queue_data.get("eventos", [])
    pending_events = [
        ev
        for ev in eventos
        if ev.get("status") == target_status
        and (args.event_id is None or ev.get("id_evento") == args.event_id)
    ]

    if not pending_events:
        logger.info("Nenhum evento '%s' para processar na fila.", target_status)
        catalog = build_catalog(queue_data, bbox_meta, existing_catalog=existing_catalog)
        save_json(CATALOG_PATH, catalog)
        return 0

    if args.max_events > 0:
        pending_events = pending_events[: args.max_events]

    init_gee()
    logger.info(
        "Iniciando processamento de %d evento(s) com status '%s'...",
        len(pending_events),
        target_status,
    )

    contadores = {
        "processado": 0,
        "sem_cicatriz_detectada": 0,
        "pendente": 0,
        "expirado": 0,
        "erro": 0,
    }

    for idx, ev in enumerate(pending_events, start=1):
        now_iso = utc_now_iso()
        try:
            result = process_single_event(
                id_evento=ev["id_evento"],
                lat=float(ev["lat"]),
                lon=float(ev["lon"]),
                data_foco_str=ev["data_foco"],
                satelite_foco=ev.get("satelite_foco", "NASA FIRMS"),
                buffer_m=args.buffer_m,
                pre_days=args.pre_days,
                post_days=args.post_days,
                expire_days=args.expire_days,
                max_cloud_pct=args.max_cloud_pct,
                dnbr_threshold=args.dnbr_threshold,
                min_area_ha=args.min_area_ha,
                min_ndvi_pre=args.min_ndvi_pre,
                max_nbr_pos=args.max_nbr_pos,
                max_nir_pos=args.max_nir_pos,
                max_dist_m=args.max_dist_m,
                municipio=bbox_meta.get("municipio", "São Carlos"),
                uf=bbox_meta.get("uf", "SP"),
                cod_ibge=int(bbox_meta.get("cod_ibge", 3548906)),
            )

            ev["status"] = result["status"]
            ev["ultima_verificacao_gee"] = now_iso
            ev["atualizado_em"] = now_iso
            ev["data_imagem_pos"] = result["data_imagem_pos"]
            ev["area_ha"] = result["area_ha"]
            ev["dnbr_medio"] = result["dnbr_medio"]
            ev["dnbr_max"] = result.get("dnbr_max")
            ev["severidade"] = result.get("severidade")
            ev["severidade_classes"] = result.get("severidade_classes")
            ev["nuvens_pos_pct"] = result.get("nuvens_pos_pct")
            ev["geojson_path"] = result["geojson_path"]
            ev["observacao"] = result["observacao"]

            contadores[result["status"]] = contadores.get(result["status"], 0) + 1
        except Exception as exc:
            logger.exception("Erro ao processar evento %s: %s", ev.get("id_evento"), exc)
            ev["ultima_verificacao_gee"] = now_iso
            ev["atualizado_em"] = now_iso
            ev["observacao"] = f"Erro temporário no processamento GEE: {str(exc)[:180]}"
            contadores["erro"] += 1

        if idx % 10 == 0:
            queue_data["atualizado_em"] = utc_now_iso()
            save_json(QUEUE_PATH, queue_data)
            save_json(
                CATALOG_PATH,
                build_catalog(queue_data, bbox_meta, existing_catalog=existing_catalog),
            )
            logger.info("Checkpoint salvo (%d/%d eventos processados).", idx, len(pending_events))

    queue_data["atualizado_em"] = utc_now_iso()
    save_json(QUEUE_PATH, queue_data)

    catalog = build_catalog(queue_data, bbox_meta, existing_catalog=existing_catalog)
    save_json(CATALOG_PATH, catalog)

    logger.info(
        "Processamento concluído | processado=%d | sem_cicatriz=%d | pendente=%d | expirado=%d | erro=%d",
        contadores["processado"],
        contadores["sem_cicatriz_detectada"],
        contadores["pendente"],
        contadores["expirado"],
        contadores["erro"],
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    """Ponto de entrada do processador de cicatrizes via GEE."""
    if load_dotenv is not None:
        load_dotenv(ROOT_DIR / ".env")

    args = parse_args(argv)
    bbox_meta = load_json(BBOX_PATH)

    if any(val is not None for val in (args.lat, args.lon, args.date)):
        return run_manual_mode(args, bbox_meta)

    return run_queue_mode(args, bbox_meta)


if __name__ == "__main__":
    sys.exit(main())
