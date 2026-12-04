#!/usr/bin/env python3
"""
Consulta diária de focos de calor em São Carlos (SP) via NASA FIRMS e INPE BDQueimadas.

Fluxo executado:
1. Carrega a bounding box e o código IBGE do município em `data/sao_carlos_bbox.json`.
2. Consulta a API Area v2 do NASA FIRMS (VIIRS/MODIS) e os CSVs diários públicos
   do BDQueimadas/INPE (filtrando por `municipio_id == 3548906`).
3. Agrupa focos próximos de ambas as fontes (mesma data e raio < 1,5 km) em um único evento.
4. Atualiza `data/fila_eventos.json` evitando duplicidades com eventos já registrados.
5. Sincroniza os eventos pendentes no catálogo público `site/data/catalogo.json`.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import math
import os
import sys
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    import requests
except ImportError:
    requests = None  # type: ignore[assignment]

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None  # type: ignore[assignment]


# Caminhos principais relativos à raiz do repositório
ROOT_DIR = Path(__file__).resolve().parent.parent
BBOX_PATH = ROOT_DIR / "data" / "sao_carlos_bbox.json"
QUEUE_PATH = ROOT_DIR / "data" / "fila_eventos.json"
CATALOG_PATH = ROOT_DIR / "site" / "data" / "catalogo.json"

FIRMS_AREA_URL = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"
INPE_DAILY_CSV_BASE = (
    "https://dataserver-coids.inpe.br/queimadas/queimadas/focos/csv/diario/Brasil"
)
DEFAULT_SOURCES = [
    "VIIRS_SNPP_NRT",
    "VIIRS_NOAA20_NRT",
    "VIIRS_NOAA21_NRT",
    "MODIS_NRT",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%SZ",
)
logger = logging.getLogger("check_fires")


def utc_now_iso() -> str:
    """Retorna o timestamp atual em UTC no formato ISO-8601."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calcula a distância geodésica aproximada em quilômetros entre dois pontos."""
    raio_terra_km = 6371.0088
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return raio_terra_km * c


def format_acq_time(raw_time: str | None) -> str:
    """Converte o campo acq_time do FIRMS (ex: '415' ou '1742') para 'HH:MM' UTC."""
    digits = "".join(ch for ch in str(raw_time or "") if ch.isdigit())
    if not digits:
        return "00:00"
    padded = digits.zfill(4)[-4:]
    return f"{padded[:2]}:{padded[2:]}"


def normalize_satellite_name(row: dict[str, str], source: str) -> str:
    """Padroniza o nome do satélite/sensor retornado pelo NASA FIRMS."""
    sat = (row.get("satellite") or "").strip()
    instrument = (row.get("instrument") or "").strip()
    mapping = {
        "N": "SNPP",
        "N20": "NOAA-20",
        "N21": "NOAA-21",
        "1": "NOAA-20",
        "T": "Terra",
        "A": "Aqua",
        "Terra": "Terra",
        "Aqua": "Aqua",
    }
    sat_label = mapping.get(sat, sat)
    if instrument and sat_label:
        return f"{instrument} ({sat_label})"
    if sat_label:
        return sat_label
    return source


def normalize_confidence(raw_conf: str | None) -> str:
    """Normaliza a confiança do foco (numérica no MODIS ou h/n/l no VIIRS)."""
    val = str(raw_conf or "").strip()
    if not val:
        return "desconhecida"
    low = val.lower()
    viirs_map = {"l": "baixa", "n": "nominal", "h": "alta"}
    if low in viirs_map:
        return viirs_map[low]
    try:
        num = float(val)
        if num >= 80:
            return f"alta ({int(num)}%)"
        if num >= 40:
            return f"nominal ({int(num)}%)"
        return f"baixa ({int(num)}%)"
    except ValueError:
        return val


def confidence_rank(conf_label: str) -> int:
    """Retorna peso de ordenação para escolher a maior confiança do agrupamento."""
    low = conf_label.lower()
    if low.startswith("alta"):
        return 3
    if low.startswith("nominal"):
        return 2
    if low.startswith("baixa"):
        return 1
    return 0


def parse_firms_csv(csv_text: str, source: str) -> list[dict[str, Any]]:
    """
    Faz o parsing do CSV retornado pela API NASA FIRMS.

    A API do FIRMS pode retornar HTTP 200 com mensagens de erro em texto puro
    (como 'Invalid MAP_KEY' ou 'Invalid area coordinates'). Esta função valida
    explicitamente o cabeçalho CSV antes de processar as linhas.
    """
    stripped = csv_text.strip()
    if not stripped:
        return []

    first_line = stripped.splitlines()[0].strip()
    lower_first = first_line.lower()
    if "invalid" in lower_first or "error" in lower_first or "exceed" in lower_first:
        raise RuntimeError(f"Erro retornado pela API NASA FIRMS ({source}): {first_line}")

    reader = csv.DictReader(io.StringIO(stripped))
    if not reader.fieldnames:
        raise RuntimeError(f"Resposta vazia ou sem cabeçalho CSV do NASA FIRMS ({source}).")

    fields_lower = {f.strip().lower() for f in reader.fieldnames}
    if "latitude" not in fields_lower or "longitude" not in fields_lower:
        raise RuntimeError(
            f"Cabeçalho inesperado do NASA FIRMS ({source}): {reader.fieldnames}"
        )

    hotspots: list[dict[str, Any]] = []
    for row in reader:
        try:
            lat = float(row["latitude"])
            lon = float(row["longitude"])
            acq_date = (row.get("acq_date") or "").strip()
            if not acq_date:
                continue
            frp_raw = row.get("frp")
            frp = float(frp_raw) if frp_raw not in (None, "") else 0.0
            hotspots.append(
                {
                    "lat": lat,
                    "lon": lon,
                    "acq_date": acq_date,
                    "hora_utc": format_acq_time(row.get("acq_time")),
                    "satelite": normalize_satellite_name(row, source),
                    "frp": frp,
                    "confianca": normalize_confidence(row.get("confidence")),
                    "source": source,
                }
            )
        except (KeyError, ValueError) as exc:
            logger.warning("Linha ignorada em %s por erro de formato: %s", source, exc)
    return hotspots


def fetch_firms_csv(
    map_key: str,
    source: str,
    bbox: dict[str, float],
    days: int,
    target_date: str | None = None,
) -> list[dict[str, Any]]:
    """Consulta um sensor específico na API Area v2 do NASA FIRMS."""
    if requests is None:
        raise RuntimeError(
            "Dependência 'requests' não instalada. Execute: pip install -r requirements.txt"
        )

    area_str = f"{bbox['west']},{bbox['south']},{bbox['east']},{bbox['north']}"
    url = f"{FIRMS_AREA_URL}/{map_key}/{source}/{area_str}/{days}"
    if target_date:
        url = f"{url}/{target_date}"

    logger.info("Consultando NASA FIRMS (%s) para %s dia(s)...", source, days)
    response = requests.get(url, timeout=45)
    if response.status_code != 200:
        raise RuntimeError(
            f"Falha HTTP {response.status_code} ao consultar {source}: {response.text[:200]}"
        )

    return parse_firms_csv(response.text, source)


def parse_inpe_csv(
    csv_text: str,
    cod_ibge: int,
    bbox: dict[str, float],
) -> list[dict[str, Any]]:
    """
    Faz o parsing do CSV diário do BDQueimadas/INPE filtrando para São Carlos (IBGE).

    Quando `municipio_id` estiver preenchido, filtra estritamente por `cod_ibge`;
    caso contrário, usa a bounding box do município como fallback.
    """
    stripped = csv_text.strip()
    if not stripped:
        return []

    reader = csv.DictReader(io.StringIO(stripped))
    if not reader.fieldnames:
        return []

    fields_lower = {f.strip().lower() for f in reader.fieldnames}
    if "lat" not in fields_lower or "lon" not in fields_lower:
        raise RuntimeError(f"Cabeçalho inesperado no CSV do BDQueimadas: {reader.fieldnames}")

    cod_ibge_str = str(cod_ibge)
    hotspots: list[dict[str, Any]] = []
    for row in reader:
        try:
            lat = float(str(row["lat"]).strip())
            lon = float(str(row["lon"]).strip())
            mun_id = (row.get("municipio_id") or "").strip()
            if mun_id:
                if mun_id != cod_ibge_str:
                    continue
            else:
                if not (
                    bbox["south"] <= lat <= bbox["north"]
                    and bbox["west"] <= lon <= bbox["east"]
                ):
                    continue

            dt_raw = (row.get("data_hora_gmt") or "").strip()
            if not dt_raw:
                continue
            dt_parts = dt_raw.split()
            acq_date = dt_parts[0]
            hora_utc = dt_parts[1][:5] if len(dt_parts) > 1 and len(dt_parts[1]) >= 5 else "00:00"

            sat_raw = (row.get("satelite") or "INPE").strip()
            sat_label = sat_raw if sat_raw.upper().startswith("INPE") else f"INPE/{sat_raw}"

            frp_raw = (row.get("frp") or "").strip()
            frp = float(frp_raw) if frp_raw else 0.0

            hotspots.append(
                {
                    "lat": lat,
                    "lon": lon,
                    "acq_date": acq_date,
                    "hora_utc": hora_utc,
                    "satelite": sat_label,
                    "frp": frp,
                    "confianca": "oficial (INPE)",
                    "source": "INPE_BDQUEIMADAS",
                }
            )
        except (KeyError, ValueError) as exc:
            logger.warning("Linha ignorada no BDQueimadas por erro de formato: %s", exc)
    return hotspots


def fetch_inpe_bdqueimadas(
    cod_ibge: int,
    bbox: dict[str, float],
    days: int,
    target_date: str | None = None,
) -> list[dict[str, Any]]:
    """Consulta os arquivos CSV diários públicos do BDQueimadas (INPE)."""
    if requests is None:
        raise RuntimeError(
            "Dependência 'requests' não instalada. Execute: pip install -r requirements.txt"
        )

    end_day = (
        date.fromisoformat(target_date)
        if target_date
        else datetime.now(timezone.utc).date()
    )
    all_spots: list[dict[str, Any]] = []

    for offset in range(days):
        day_obj = end_day - timedelta(days=offset)
        day_compact = day_obj.strftime("%Y%m%d")
        url = f"{INPE_DAILY_CSV_BASE}/focos_diario_br_{day_compact}.csv"
        logger.info("Consultando INPE BDQueimadas (%s)...", day_obj.isoformat())

        resp = requests.get(url, timeout=60)
        if resp.status_code == 404:
            logger.info(
                "Arquivo diário do BDQueimadas para %s ainda não publicado (HTTP 404).",
                day_obj.isoformat(),
            )
            continue
        if resp.status_code != 200:
            raise RuntimeError(
                f"Falha HTTP {resp.status_code} ao consultar BDQueimadas ({day_obj.isoformat()})."
            )

        resp.encoding = "utf-8"
        day_spots = parse_inpe_csv(resp.text, cod_ibge=cod_ibge, bbox=bbox)
        logger.info(
            "BDQueimadas %s: %d foco(s) encontrado(s) em São Carlos (IBGE %s).",
            day_obj.isoformat(),
            len(day_spots),
            cod_ibge,
        )
        all_spots.extend(day_spots)

    return all_spots


def cluster_hotspots(
    hotspots: list[dict[str, Any]],
    radius_km: float = 1.5,
) -> list[dict[str, Any]]:
    """
    Agrupa focos de calor da mesma data que estejam a menos de `radius_km`.

    Usa agrupamento por componentes conexos (single-linkage): se o foco A está
    a < 1,5 km de B e B a < 1,5 km de C no mesmo dia, A, B e C formam um
    único evento com centroide médio.
    """
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for spot in hotspots:
        by_date[spot["acq_date"]].append(spot)

    clusters: list[dict[str, Any]] = []
    for acq_date in sorted(by_date.keys()):
        day_spots = by_date[acq_date]
        visited = [False] * len(day_spots)

        for idx in range(len(day_spots)):
            if visited[idx]:
                continue

            component: list[dict[str, Any]] = []
            queue = deque([idx])
            visited[idx] = True

            while queue:
                curr = queue.popleft()
                spot_curr = day_spots[curr]
                component.append(spot_curr)

                for nxt in range(len(day_spots)):
                    if visited[nxt]:
                        continue
                    dist = haversine_km(
                        spot_curr["lat"],
                        spot_curr["lon"],
                        day_spots[nxt]["lat"],
                        day_spots[nxt]["lon"],
                    )
                    if dist < radius_km:
                        visited[nxt] = True
                        queue.append(nxt)

            lat_mean = round(sum(s["lat"] for s in component) / len(component), 6)
            lon_mean = round(sum(s["lon"] for s in component) / len(component), 6)
            satellites = sorted({s["satelite"] for s in component})
            earliest_time = min(s["hora_utc"] for s in component)
            frp_max = round(max(s["frp"] for s in component), 2)
            best_conf = max(component, key=lambda s: confidence_rank(s["confianca"]))[
                "confianca"
            ]

            clusters.append(
                {
                    "data_foco": acq_date,
                    "hora_foco_utc": earliest_time,
                    "lat": lat_mean,
                    "lon": lon_mean,
                    "num_focos": len(component),
                    "satelite_foco": ", ".join(satellites),
                    "frp_max_mw": frp_max,
                    "confianca": best_conf,
                }
            )

    return clusters


def next_event_id(existing_events: list[dict[str, Any]], data_foco: str) -> str:
    """Gera o próximo identificador sequencial no padrão SC-YYYYMMDD-NNN."""
    date_compact = data_foco.replace("-", "")
    prefix = f"SC-{date_compact}-"
    max_seq = 0
    for ev in existing_events:
        ev_id = str(ev.get("id_evento", ""))
        if ev_id.startswith(prefix):
            try:
                seq = int(ev_id.split("-")[-1])
                max_seq = max(max_seq, seq)
            except ValueError:
                continue
    return f"{prefix}{max_seq + 1:03d}"


def merge_clusters_into_queue(
    queue_data: dict[str, Any],
    clusters: list[dict[str, Any]],
    radius_km: float = 1.5,
) -> tuple[int, int]:
    """
    Integra novos agrupamentos na fila de eventos sem gerar duplicidades.

    Retorna uma tupla `(novos_eventos, eventos_atualizados)`.
    """
    eventos = queue_data.setdefault("eventos", [])
    now_iso = utc_now_iso()
    novos = 0
    atualizados = 0

    for cluster in clusters:
        matched_event: dict[str, Any] | None = None
        for ev in eventos:
            if ev.get("data_foco") != cluster["data_foco"]:
                continue
            dist = haversine_km(
                float(ev["lat"]),
                float(ev["lon"]),
                cluster["lat"],
                cluster["lon"],
            )
            if dist < radius_km:
                matched_event = ev
                break

        if matched_event is not None:
            if matched_event.get("status") == "pendente":
                merged_sats = sorted(
                    {
                        s.strip()
                        for s in (
                            f"{matched_event.get('satelite_foco', '')}, {cluster['satelite_foco']}"
                        ).split(",")
                        if s.strip()
                    }
                )
                changed = False
                if cluster["num_focos"] > int(matched_event.get("num_focos", 0)):
                    matched_event["num_focos"] = cluster["num_focos"]
                    changed = True
                new_sat_str = ", ".join(merged_sats)
                if new_sat_str and new_sat_str != matched_event.get("satelite_foco"):
                    matched_event["satelite_foco"] = new_sat_str
                    changed = True
                if cluster["frp_max_mw"] > float(matched_event.get("frp_max_mw") or 0.0):
                    matched_event["frp_max_mw"] = cluster["frp_max_mw"]
                    changed = True
                if changed:
                    matched_event["atualizado_em"] = now_iso
                    atualizados += 1
            continue

        new_id = next_event_id(eventos, cluster["data_foco"])
        eventos.append(
            {
                "id_evento": new_id,
                "data_foco": cluster["data_foco"],
                "hora_foco_utc": cluster["hora_foco_utc"],
                "lat": cluster["lat"],
                "lon": cluster["lon"],
                "num_focos": cluster["num_focos"],
                "satelite_foco": cluster["satelite_foco"],
                "frp_max_mw": cluster["frp_max_mw"],
                "confianca": cluster["confianca"],
                "status": "pendente",
                "criado_em": now_iso,
                "atualizado_em": now_iso,
                "ultima_verificacao_gee": None,
                "data_imagem_pos": None,
                "area_ha": None,
                "dnbr_medio": None,
                "geojson_path": None,
                "observacao": "Aguardando imagem Sentinel-2 limpa pós-fogo.",
            }
        )
        novos += 1

    eventos.sort(key=lambda e: (e.get("data_foco", ""), e.get("id_evento", "")), reverse=True)
    queue_data["atualizado_em"] = now_iso
    return novos, atualizados


def sync_catalog_from_queue(
    queue_data: dict[str, Any],
    catalog_path: Path,
    bbox_meta: dict[str, Any],
) -> None:
    """
    Atualiza a lista de focos pendentes e os contadores em `site/data/catalogo.json`,
    preservando as cicatrizes já processadas.
    """
    existing_catalog = load_json(
        catalog_path,
        default={
            "atualizado_em": None,
            "municipio": bbox_meta.get("municipio", "São Carlos"),
            "uf": bbox_meta.get("uf", "SP"),
            "cod_ibge": bbox_meta.get("cod_ibge", 3548906),
            "resumo": {
                "total_cicatrizes": 0,
                "area_total_ha": 0.0,
                "focos_pendentes": 0,
            },
            "cicatrizes": [],
            "pendentes": [],
        },
    )

    cicatrizes = existing_catalog.get("cicatrizes", [])
    pendentes = [
        {
            "id_evento": ev["id_evento"],
            "data_foco": ev["data_foco"],
            "hora_foco_utc": ev.get("hora_foco_utc"),
            "lat": ev["lat"],
            "lon": ev["lon"],
            "num_focos": ev.get("num_focos", 1),
            "satelite_foco": ev.get("satelite_foco", ""),
            "frp_max_mw": ev.get("frp_max_mw"),
            "confianca": ev.get("confianca"),
            "status": ev.get("status", "pendente"),
            "observacao": ev.get("observacao", "Aguardando imagem Sentinel-2 limpa pós-fogo."),
        }
        for ev in queue_data.get("eventos", [])
        if ev.get("status") == "pendente"
    ]
    pendentes.sort(key=lambda p: (p.get("data_foco", ""), p.get("id_evento", "")), reverse=True)

    area_total = round(sum(float(c.get("area_ha") or 0.0) for c in cicatrizes), 2)
    catalog_out = {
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
    save_json(catalog_path, catalog_out)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Configura os argumentos de linha de comando."""
    parser = argparse.ArgumentParser(
        description="Consulta focos de calor do NASA FIRMS em São Carlos (SP) e atualiza a fila."
    )
    parser.add_argument(
        "--days",
        type=int,
        default=2,
        choices=range(1, 11),
        metavar="1..10",
        help="Quantidade de dias retroativos a consultar no FIRMS (padrão: 2).",
    )
    parser.add_argument(
        "--date",
        type=str,
        default=None,
        help="Data inicial opcional (YYYY-MM-DD) para consulta histórica no FIRMS.",
    )
    parser.add_argument(
        "--radius-km",
        type=float,
        default=1.5,
        help="Raio máximo em km para agrupar focos do mesmo dia (padrão: 1.5).",
    )
    parser.add_argument(
        "--sources",
        nargs="+",
        default=DEFAULT_SOURCES,
        help="Lista de fontes FIRMS (padrão: VIIRS_SNPP_NRT VIIRS_NOAA20_NRT VIIRS_NOAA21_NRT MODIS_NRT).",
    )
    parser.add_argument(
        "--disable-bdqueimadas",
        action="store_true",
        help="Desativa a consulta complementar aos CSVs públicos do BDQueimadas (INPE).",
    )
    parser.add_argument(
        "--bdqueimadas-only",
        action="store_true",
        help="Consulta apenas o BDQueimadas (INPE), sem exigir FIRMS_MAP_KEY.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Executa a consulta e exibe o resumo sem gravar arquivos.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Ponto de entrada do script de verificação de focos."""
    if load_dotenv is not None:
        load_dotenv(ROOT_DIR / ".env")

    args = parse_args(argv)

    if args.date:
        try:
            datetime.strptime(args.date, "%Y-%m-%d")
        except ValueError:
            logger.error("Formato inválido para --date: '%s'. Use YYYY-MM-DD.", args.date)
            return 1

    map_key = (os.getenv("FIRMS_MAP_KEY") or "").strip()
    if not args.bdqueimadas_only and not map_key:
        logger.error(
            "Variável de ambiente FIRMS_MAP_KEY não definida. "
            "Configure-a no .env, nos Secrets do GitHub Actions ou use --bdqueimadas-only."
        )
        return 1

    bbox_meta = load_json(BBOX_PATH)
    bbox = bbox_meta["bbox"]
    cod_ibge = int(bbox_meta.get("cod_ibge", 3548906))
    logger.info(
        "Área monitorada: %s (%s) | IBGE %s | bbox=[%s, %s, %s, %s]",
        bbox_meta.get("municipio"),
        bbox_meta.get("uf"),
        cod_ibge,
        bbox["west"],
        bbox["south"],
        bbox["east"],
        bbox["north"],
    )

    all_hotspots: list[dict[str, Any]] = []
    if not args.bdqueimadas_only:
        for source in args.sources:
            try:
                spots = fetch_firms_csv(
                    map_key=map_key,
                    source=source,
                    bbox=bbox,
                    days=args.days,
                    target_date=args.date,
                )
                logger.info("Fonte %s: %d foco(s) bruto(s) retornado(s).", source, len(spots))
                all_hotspots.extend(spots)
            except Exception as exc:
                # Erros de chave/autenticação devem interromper imediatamente
                msg = str(exc)
                if "MAP_KEY" in msg.upper() or "401" in msg or "403" in msg:
                    logger.error("%s", msg)
                    return 1
                logger.warning("Falha ao consultar %s (continuando demais fontes): %s", source, msg)

    if not args.disable_bdqueimadas:
        try:
            inpe_spots = fetch_inpe_bdqueimadas(
                cod_ibge=cod_ibge,
                bbox=bbox,
                days=args.days,
                target_date=args.date,
            )
            all_hotspots.extend(inpe_spots)
        except Exception as exc:
            logger.warning("Falha ao consultar INPE BDQueimadas (continuando): %s", exc)

    clusters = cluster_hotspots(all_hotspots, radius_km=args.radius_km)
    logger.info(
        "Total de focos brutos: %d | Eventos agrupados (raio < %.1f km): %d",
        len(all_hotspots),
        args.radius_km,
        len(clusters),
    )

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

    novos, atualizados = merge_clusters_into_queue(
        queue_data=queue_data,
        clusters=clusters,
        radius_km=args.radius_km,
    )

    if args.dry_run:
        logger.info(
            "[DRY-RUN] Novos eventos: %d | Eventos atualizados: %d | Total na fila: %d",
            novos,
            atualizados,
            len(queue_data["eventos"]),
        )
        return 0

    save_json(QUEUE_PATH, queue_data)
    sync_catalog_from_queue(queue_data, CATALOG_PATH, bbox_meta)
    logger.info(
        "Fila atualizada com sucesso. Novos: %d | Atualizados: %d | Total na fila: %d",
        novos,
        atualizados,
        len(queue_data["eventos"]),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
