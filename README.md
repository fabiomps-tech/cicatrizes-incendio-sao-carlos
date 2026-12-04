# Cicatrizes de Incêndio — São Carlos (SP)

Sistema automatizado de detecção de focos de calor em **São Carlos (SP)** (código IBGE `3548906`) via **NASA FIRMS (VIIRS/MODIS)** e **INPE BDQueimadas**, monitoramento de passagem limpa do satélite **Sentinel-2** via **Google Earth Engine (GEE)**, vetorização de cicatrizes de queimada por **dNBR** em **GeoJSON** e publicação contínua em um mapa interativo no **GitHub Pages**.

---

## Como funciona o pipeline

1. **`scripts/check_fires.py`**
   - Consulta a API Area v2 do NASA FIRMS na bounding box de São Carlos (`data/sao_carlos_bbox.json`) e os arquivos diários públicos do **INPE BDQueimadas** (filtrando pelo código IBGE `3548906`).
   - Agrupa focos próximos de ambas as fontes (mesma data e distância `< 1,5 km`) em um único evento.
   - Registra novos eventos em `data/fila_eventos.json` com status `pendente` e sincroniza os focos pendentes em `site/data/catalogo.json`.

2. **`scripts/process_scars.py`**
   - Lê os eventos `pendente` em `data/fila_eventos.json` e cria um buffer de **3 km** ao redor do centroide de cada foco.
   - Busca imagens `COPERNICUS/S2_SR_HARMONIZED` combinadas com `GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED` (usando a banda `SCL` como fallback).
   - Calcula o mosaico mediano limpo **pré-fogo** ($D-30$ a $D-1$) e procura a **primeira imagem limpa pós-fogo** entre $D+1$ e $D+20$ com menos de **20%** de nuvens no buffer.
   - Caso haja imagem limpa, calcula `NBR = (B8 - B12) / (B8 + B12)` e `dNBR = NBR_pre - NBR_pos`, aplica filtros espectrais e espaciais anti-falso positivo (`dNBR > 0.20`, `NDVI_pre > 0.20`, `dNDVI > 0.05`, `NBR_pos < 0.15`, escurecimento no NIR `B8_pos < 0.18` e `< 90%` do pré-fogo, máscara de água `NDWI < 0.10`, área `>= 0,5 ha` e proximidade `<= 1000 m` do foco), vetoriza com `reduceToVectors` (20 m, `EPSG:4326`), salva em `site/data/cicatrizes/{id_evento}.geojson` e atualiza `site/data/catalogo.json`.
   - Eventos com mais de 25 dias sem imagem válida são marcados como `expirado`.

3. **GitHub Actions + GitHub Pages (`site/`)**
   - `.github/workflows/daily_pipeline.yml` roda diariamente às `10:00 UTC` (`07:00 BRT`) e faz commit automático dos resultados em `data/` e `site/data/`.
   - `.github/workflows/deploy_pages.yml` publica diretamente a pasta `site/` no GitHub Pages após alterações em `site/` ou conclusão bem-sucedida do pipeline diário.

---

## Estrutura do Projeto

```text
cicatrizes-incendio-sao-carlos/
├── .github/workflows/
│   ├── daily_pipeline.yml       # Cron diário (FIRMS + GEE + commit automático)
│   └── deploy_pages.yml         # Publicação automática da pasta site/ no Pages
├── data/
│   ├── sao_carlos_bbox.json     # Bounding box e centroide de São Carlos (IBGE 3548906)
│   └── fila_eventos.json        # Estado dos eventos (pendente/processado/sem_cicatriz_detectada/expirado)
├── scripts/
│   ├── check_fires.py           # Coleta e agrupamento de focos via NASA FIRMS
│   └── process_scars.py         # Cálculo de dNBR e vetorização via Google Earth Engine
├── site/
│   ├── index.html               # Painel interativo (Leaflet + KPIs + filtros)
│   ├── style.css                # Tema escuro responsivo
│   ├── app.js                   # Mapa, lista de eventos, exportação GeoJSON e CSV
│   └── data/
│       ├── catalogo.json        # Catálogo consumido pelo site estático
│       └── cicatrizes/          # GeoJSONs prontos para QGIS
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

---

## 1. Como obter a chave gratuita do NASA FIRMS (`FIRMS_MAP_KEY`)

1. Acesse [https://firms.modaps.eosdis.nasa.gov/api/area/](https://firms.modaps.eosdis.nasa.gov/api/area/).
2. Clique em **Get MAP_KEY** e informe seu e-mail institucional ou pessoal.
3. A chave gratuita (`MAP_KEY`) será enviada imediatamente para o seu e-mail.

---

## 2. Como criar a Service Account no Google Earth Engine

1. No [Google Cloud Console](https://console.cloud.google.com/), crie ou selecione um projeto (ex.: `sao-carlos-queimadas`).
2. Ative a API **Google Earth Engine API** (*APIs e Serviços → Biblioteca → Google Earth Engine API → Ativar*).
3. Registre o projeto para uso no Earth Engine (caso ainda não esteja registrado) em [https://code.earthengine.google.com/register](https://code.earthengine.google.com/register).
4. Vá em **IAM e administrador → Contas de serviço → Criar conta de serviço** (ex.: `gee-cicatrizes`).
5. Atribua a permissão **Earth Engine Resource Writer** (ou *Earth Engine Resource Admin* / *Editor* conforme política do projeto).
6. Na conta criada, abra a aba **Chaves → Adicionar chave → Criar nova chave → JSON** e baixe o arquivo `.json`.
7. Anote:
   - `client_email` do JSON (será o `GEE_SERVICE_ACCOUNT`, ex.: `gee-cicatrizes@seu-projeto.iam.gserviceaccount.com`)
   - O conteúdo completo do arquivo JSON baixado (será o `GEE_PRIVATE_KEY_JSON`).

---

## 3. Como configurar os Secrets e ativar o GitHub Pages

No repositório do GitHub:

1. Vá em **Settings → Secrets and variables → Actions → New repository secret** e crie os três secrets:
   - `FIRMS_MAP_KEY`: sua chave da API NASA FIRMS.
   - `GEE_SERVICE_ACCOUNT`: o e-mail da Service Account (`client_email`).
   - `GEE_PRIVATE_KEY_JSON`: o conteúdo JSON completo da chave privada da Service Account.

2. Ative o **GitHub Pages** apontando para a pasta `site/`:
   - Vá em **Settings → Pages**.
   - Em **Build and deployment → Source**, selecione **GitHub Actions**.
   - O workflow `.github/workflows/deploy_pages.yml` publicará automaticamente o conteúdo da pasta `site/`.
   - *(Opcional)* Para o workflow diário conseguir fazer push e disparar o deploy sem bloqueios, verifique em **Settings → Actions → General → Workflow permissions** se **Read and write permissions** está habilitado.

---

## 4. Como testar localmente

### Instalação e variáveis de ambiente

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# Linux/macOS:
# source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
```

Preencha `.env` com sua `FIRMS_MAP_KEY` e credenciais GEE (`GEE_SERVICE_ACCOUNT` e caminho para `service-account.json` em `GEE_PRIVATE_KEY_JSON`).

### Teste em incêndio histórico real de São Carlos (CLI)

```bash
python scripts/process_scars.py --lat -22.01 --lon -47.89 --date 2024-08-24
```

O comando gera o arquivo `site/data/cicatrizes/TESTE-20240824.geojson` pronto para abrir no **QGIS**. Para também exibi-lo no site local:

```bash
python scripts/process_scars.py --lat -22.01 --lon -47.89 --date 2024-08-24 --save-to-catalog
```

### Teste da coleta NASA FIRMS + fila

```bash
python scripts/check_fires.py --days 3
python scripts/process_scars.py
```

### Visualizar o site localmente

```bash
python -m http.server 8000 --directory site
```

Abra [http://localhost:8000](http://localhost:8000) no navegador. Caso ainda não existam eventos processados, utilize o botão **Carregar Exemplo Demonstrativo** na interface.
