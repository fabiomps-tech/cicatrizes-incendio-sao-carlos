#!/usr/bin/env python3
"""
Carga histórica de focos de calor em São Carlos (SP) via CSVs mensais do BDQueimadas/INPE.

Faz streaming linha a linha dos arquivos mensais oficiais do INPE (2025, 2026, etc.),
filtra estritamente pelo código IBGE de São Carlos (`3548906`), agrupa focos próximos
(< 1,5 km no mesmo dia) e adiciona na fila `data/fila_eventos.json` sem duplicar eventos.
"""

from __future__ import annotations

import argparse
import csv
import io
import logging
import sys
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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%SZ",
)
logger = logging.getLogger("backfill_history")


def parse_inpe_stream_lines(
    lines: Iterable[str],
    cod_ibge: int,
) -> list[dict[str, Any]]:
    """
    Faz parsing em streaming de linhas CSV do BDQueimadas filtrando por `cod_ibge`.

    Pré-filtra cada linha pela substring `,<cod_ibge>,` antes de invocar o
    `csv.DictReader`, mantendo uso de memória mínimo mesmo em arquivos > 100 MB.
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
    if "lat" not in fields_lower or "lon" not in fields_lower or "municipio_id" not in fields_lower:
        raise RuntimeError(f"Cabeçalho inesperado no CSV mensal do BDQueimadas: {fieldnames}")

    cod_str = str(cod_ibge)
    token = f",{cod_str},"
    matched_lines: list[str] = [header_line]

    for raw_line in iterator:
        if token in raw_line:
            matched_lines.append(raw_line)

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
            dt_raw = (row.get("data_hora_gmt") or "").strip()
            if not dt_raw:
                continue
            dt_parts = dt_raw.split()
            acq_date = dt_parts[0]
            hora_utc = (
                dt_parts[1][:5] if len(dt_parts) > 1 and len(dt_parts[1]) >= 5 else "00:00"
            )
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


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Configura os argumentos de linha de comando."""
    parser = argparse.ArgumentParser(
        description="Carga histórica de focos em São Carlos (SP) via CSVs mensais do BDQueimadas/INPE."
    )
    parser.add_argument(
        "--years",
        nargs="+",
        type=int,
        default=[2025, 2026],
        help="Anos a carregar dos CSVs mensais do INPE (padrão: 2025 2026).",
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

    now_utc = datetime.now(timezone.utc)
    all_hotspots: list[dict[str, Any]] = []

    for year in sorted(set(args.years)):
        max_month = now_utc.month if year == now_utc.year else (12 if year < now_utc.year else 0)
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
