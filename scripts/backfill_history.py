#!/usr/bin/env python3
"""
Carga histórica de focos de calor em São Carlos (SP) via BDQueimadas/INPE.

Suporta tanto os arquivos anuais compactados (`focos_br_todos-sats_YYYY.zip`,
filtrando por município/UF normalizados) quanto os CSVs mensais oficiais
(`focos_mensal_br_YYYYMM.csv`, filtrando por código IBGE `3548906`), agrupa
focos próximos (< 1,5 km no mesmo dia) e adiciona na fila `data/fila_eventos.json`
sem duplicar eventos.
"""

from __future__ import annotations

import argparse
import csv
import io
import logging
import os
import sys
import tempfile
import unicodedata
import zipfile
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import requests
except ImportError:
    requests = None  # type: ignore[assignment]

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from check_fires import (  # noqa: E402
    BBOX_PATH,
    CATALOG_PATH,
    QUEUE_PATH,
    cluster_hotspots,
    load_json,
    merge_clusters_into_queue,
    save_json,
    sync_catalog_from_queue,
)

INPE_MONTHLY_CSV_BASE = (
    "https://dataserver-coids.inpe.br/queimadas/queimadas/focos/csv/mensal/Brasil"
)
INPE_ANNUAL_ZIP_BASE = (
    "https://dataserver-coids.inpe.br/queimadas/queimadas/focos/csv/anual/Brasil_todos_sats"
)
UF_TO_ESTADO = {
    "SP": "São Paulo",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%SZ",
)
logger = logging.getLogger("backfill_history")


def normalize_text(value: str) -> str:
    """Remove acentos e normaliza texto para comparação maiúscula sem espaços nas pontas."""
    decomposed = unicodedata.normalize("NFKD", value or "")
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(ascii_only.upper().strip().split())


def _extract_date_and_time(dt_raw: str) -> tuple[str, str] | None:
    """Extrai `(YYYY-MM-DD, HH:MM)` de strings de data/hora do BDQueimadas."""
    cleaned = dt_raw.strip().replace("/", "-")
    if not cleaned:
        return None
    parts = cleaned.split()
    acq_date = parts[0]
    if len(acq_date) != 10:
        return None
    hora_utc = parts[1][:5] if len(parts) > 1 and len(parts[1]) >= 5 else "00:00"
    return acq_date, hora_utc


def parse_inpe_stream_lines(
    lines: Iterable[str],
    cod_ibge: int,
    municipio: str = "São Carlos",
    estado: str = "São Paulo",
) -> list[dict[str, Any]]:
    """
    Faz parsing em streaming de linhas CSV do BDQueimadas filtrando por São Carlos.

    Suporta:
    - CSV mensal (`lat`, `lon`, `municipio_id`): pré-filtra por `,<cod_ibge>,`.
    - CSV anual (`latitude`, `longitude`, `municipio`, `estado`): pré-filtra por token
      do município e valida `municipio` e `estado` normalizados para evitar homônimos
      (ex.: São Carlos - SC).
    """
    iterator = iter(lines)
    try:
        header_line = next(iterator)
    except StopIteration:
        return []

    header_line = header_line.lstrip("\ufeff").strip()
    if not header_line:
        return []

    header_reader = csv.reader([header_line])
    fieldnames = next(header_reader, [])
    fields_lower = {f.strip().lower() for f in fieldnames}

    is_monthly_schema = {"lat", "lon", "municipio_id"} <= fields_lower
    is_annual_schema = {"latitude", "longitude", "municipio", "estado"} <= fields_lower

    if not is_monthly_schema and not is_annual_schema:
        raise RuntimeError(f"Cabeçalho inesperado no CSV do BDQueimadas: {fieldnames}")

    matched_lines: list[str] = [header_line]

    if is_monthly_schema:
        cod_str = str(cod_ibge)
        token = f",{cod_str},"
        for raw_line in iterator:
            if token in raw_line:
                matched_lines.append(raw_line.rstrip("\r\n"))

        if len(matched_lines) == 1:
            return []

        reader = csv.DictReader(io.StringIO("\n".join(matched_lines)))
        hotspots: list[dict[str, Any]] = []
        for row in reader:
            try:
                if (row.get("municipio_id") or "").strip() != cod_str:
                    continue
                lat = float(str(row["lat"]).strip())
                lon = float(str(row["lon"]).strip())
                parsed_dt = _extract_date_and_time(row.get("data_hora_gmt") or "")
                if parsed_dt is None:
                    continue
                acq_date, hora_utc = parsed_dt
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
                logger.warning("Linha ignorada no backfill BDQueimadas: %s", exc)
        return hotspots

    mun_norm = normalize_text(municipio)
    uf_norm = normalize_text(estado)
    ascii_tokens = [tok for tok in mun_norm.split() if tok.isalpha() and tok.isascii()]
    prefilter_token = max(ascii_tokens, key=len) if ascii_tokens else mun_norm

    for raw_line in iterator:
        if prefilter_token in raw_line.upper():
            matched_lines.append(raw_line.rstrip("\r\n"))

    if len(matched_lines) == 1:
        return []

    reader = csv.DictReader(io.StringIO("\n".join(matched_lines)))
    hotspots = []
    for raw_row in reader:
        try:
            row = {
                str(k).strip().lower(): (str(v).strip() if v is not None else "")
                for k, v in raw_row.items()
                if k is not None
            }
            if normalize_text(row.get("municipio", "")) != mun_norm:
                continue
            if normalize_text(row.get("estado", "")) != uf_norm:
                continue

            lat = float(row["latitude"])
            lon = float(row["longitude"])
            dt_raw = row.get("data_pas") or row.get("data_hora_gmt") or ""
            parsed_dt = _extract_date_and_time(dt_raw)
            if parsed_dt is None:
                continue
            acq_date, hora_utc = parsed_dt

            sat_raw = row.get("satelite") or "INPE"
            sat_label = sat_raw if sat_raw.upper().startswith("INPE") else f"INPE/{sat_raw}"
            frp_raw = row.get("frp", "")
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
            logger.warning("Linha ignorada no ZIP anual BDQueimadas: %s", exc)
    return hotspots


def fetch_inpe_monthly(year: int, month: int, cod_ibge: int) -> list[dict[str, Any]]:
    """Baixa em streaming um CSV mensal do INPE BDQueimadas e extrai focos de São Carlos."""
    if requests is None:
        raise RuntimeError(
            "Dependência 'requests' não instalada. Execute: pip install -r requirements.txt"
        )

    ym = f"{year}{month:02d}"
    url = f"{INPE_MONTHLY_CSV_BASE}/focos_mensal_br_{ym}.csv"
    logger.info("Consultando BDQueimadas mensal (%04d-%02d)...", year, month)

    with requests.get(url, stream=True, timeout=120) as resp:
        if resp.status_code == 404:
            logger.info("Arquivo mensal %04d-%02d não disponível (HTTP 404).", year, month)
            return []
        if resp.status_code != 200:
            raise RuntimeError(
                f"Falha HTTP {resp.status_code} ao baixar {url}"
            )
        resp.encoding = "utf-8"
        spots = parse_inpe_stream_lines(resp.iter_lines(decode_unicode=True), cod_ibge=cod_ibge)

    logger.info(
        "  -> %04d-%02d: %d foco(s) bruto(s) em São Carlos (IBGE %s).",
        year,
        month,
        len(spots),
        cod_ibge,
    )
    return spots


def fetch_inpe_annual_zip(
    year: int,
    cod_ibge: int,
    municipio: str,
    estado: str,
) -> list[dict[str, Any]] | None:
    """Baixa o arquivo anual compactado do BDQueimadas e extrai focos de São Carlos."""
    if requests is None:
        raise RuntimeError(
            "Dependência 'requests' não instalada. Execute: pip install -r requirements.txt"
        )

    url = f"{INPE_ANNUAL_ZIP_BASE}/focos_br_todos-sats_{year}.zip"
    logger.info("Consultando BDQueimadas anual compactado (%04d)...", year)

    tmp_path: str | None = None
    try:
        with requests.get(url, stream=True, timeout=300) as resp:
            if resp.status_code == 404:
                logger.info(
                    "Arquivo anual %04d não disponível (HTTP 404); usando fallback mensal.",
                    year,
                )
                return None
            if resp.status_code != 200:
                raise RuntimeError(f"Falha HTTP {resp.status_code} ao baixar {url}")

            with tempfile.NamedTemporaryFile(suffix=f"_{year}.zip", delete=False) as tmp_fh:
                tmp_path = tmp_fh.name
                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        tmp_fh.write(chunk)

        spots: list[dict[str, Any]] = []
        with zipfile.ZipFile(tmp_path, "r") as zf:
            csv_members = [name for name in zf.namelist() if name.lower().endswith(".csv")]
            for member in csv_members:
                with zf.open(member, "r") as member_stream:
                    text_stream = io.TextIOWrapper(
                        member_stream, encoding="utf-8-sig", errors="replace"
                    )
                    spots.extend(
                        parse_inpe_stream_lines(
                            text_stream,
                            cod_ibge=cod_ibge,
                            municipio=municipio,
                            estado=estado,
                        )
                    )

        logger.info(
            "  -> %04d (ZIP anual): %d foco(s) bruto(s) em %s (%s).",
            year,
            len(spots),
            municipio,
            estado,
        )
        return spots
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Configura os argumentos de linha de comando."""
    parser = argparse.ArgumentParser(
        description="Carga histórica de focos em São Carlos (SP) via BDQueimadas/INPE (anual e mensal)."
    )
    parser.add_argument(
        "--years",
        nargs="+",
        type=int,
        default=[2025, 2026],
        help="Anos a carregar do BDQueimadas/INPE (padrão: 2025 2026).",
    )
    parser.add_argument(
        "--radius-km",
        type=float,
        default=1.5,
        help="Raio máximo em km para agrupar focos do mesmo dia (padrão: 1.5).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Executa a carga sem gravar alterações em fila_eventos.json ou catalogo.json.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Ponto de entrada do carregador histórico BDQueimadas."""
    args = parse_args(argv)
    bbox_meta = load_json(BBOX_PATH)
    cod_ibge = int(bbox_meta.get("cod_ibge", 3548906))
    municipio = str(bbox_meta.get("municipio", "São Carlos"))
    uf_sigla = str(bbox_meta.get("uf", "SP")).upper()
    estado = str(bbox_meta.get("estado") or UF_TO_ESTADO.get(uf_sigla, "São Paulo"))

    now_utc = datetime.now(timezone.utc)
    all_hotspots: list[dict[str, Any]] = []
    years_unique = list(dict.fromkeys(args.years))

    for year in years_unique:
        if year > now_utc.year:
            continue

        if year < now_utc.year:
            annual_spots = fetch_inpe_annual_zip(
                year=year,
                cod_ibge=cod_ibge,
                municipio=municipio,
                estado=estado,
            )
            if annual_spots is not None:
                all_hotspots.extend(annual_spots)
                continue

        max_month = now_utc.month if year == now_utc.year else 12
        for month in range(1, max_month + 1):
            try:
                spots = fetch_inpe_monthly(year=year, month=month, cod_ibge=cod_ibge)
                all_hotspots.extend(spots)
            except Exception as exc:
                logger.warning("Falha em %04d-%02d (continuando): %s", year, month, exc)

    clusters = cluster_hotspots(all_hotspots, radius_km=args.radius_km)
    logger.info(
        "Backfill concluído | Focos brutos em São Carlos: %d | Eventos agrupados: %d",
        len(all_hotspots),
        len(clusters),
    )

    queue_data = load_json(
        QUEUE_PATH,
        default={
            "atualizado_em": None,
            "municipio": bbox_meta.get("municipio", "São Carlos"),
            "uf": bbox_meta.get("uf", "SP"),
            "cod_ibge": cod_ibge,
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
            "[DRY-RUN] Novos eventos: %d | Atualizados: %d | Total na fila: %d",
            novos,
            atualizados,
            len(queue_data["eventos"]),
        )
        return 0

    save_json(QUEUE_PATH, queue_data)
    sync_catalog_from_queue(queue_data, CATALOG_PATH, bbox_meta)
    logger.info(
        "Fila e catálogo atualizados! Novos: %d | Atualizados: %d | Total na fila: %d",
        novos,
        atualizados,
        len(queue_data["eventos"]),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
