# Backup de Microsoft Fabric OneLake a ADLS Gen2 con AzCopy

Solucion de referencia para respaldar workspaces completos de Microsoft Fabric OneLake hacia ADLS Gen2 usando AzCopy como motor de copia.

El objetivo es replicar de forma automatizada lo que haria un usuario al abrir OneLake Explorer, seleccionar una carpeta de workspace como `DC Logicalis` y copiarla recursivamente a una carpeta de ADLS Gen2. No se interpreta si lo que hay dentro es un Lakehouse, Warehouse, Notebook, Pipeline u otro tipo de item: se copia la carpeta completa.

## Arquitectura recomendada

```text
Orquestador
  - Azure DevOps scheduled pipeline
  - Azure Container Apps Job
  - Azure Automation Hybrid Worker
  - ADF Custom Activity / Azure Batch
  - cron en VM controlada
        |
        v
Runner Bash
  - lee configuracion JSON con jq
  - evalua schedule por workspace
  - mantiene estado JSON y auditoria JSONL
  - construye comandos AzCopy
        |
        v
AzCopy
  origen : https://onelake.dfs.fabric.microsoft.com/<workspace>
  destino: https://<storage>.dfs.core.windows.net/<container>/<prefijo>
        |
        v
ADLS Gen2 backup account
```

AzCopy hace la transferencia pesada. El runner solo resuelve configuracion, periodicidad, estado, auditoria y parametros de comando.

## Que copia exactamente

Cada job se define a nivel de carpeta de workspace. La unidad de copia es la carpeta del workspace completa:

```json
{
  "id": "dc-logicalis-workspace-daily",
  "enabled": true,
  "schedule": {
    "type": "daily",
    "timeUtc": "02:00"
  },
  "source": {
    "workspace": "DC Logicalis",
    "workspaceReference": "DC Logicalis",
    "workspaceAlias": "DC Logicalis",
    "path": ""
  },
  "destination": {
    "urlTemplate": "https://<storage-account>.dfs.core.windows.net/fabric-onelake-backups/fabric-workspaces/{workspace_url}/daily/{yyyy}/{MM}/{dd}"
  },
  "copy": {
    "overwrite": true,
    "dryRun": false,
    "extraArgs": ["--log-level=INFO"]
  }
}
```

Con `source.path` vacio, el origen es la raiz del workspace OneLake:

```text
https://onelake.dfs.fabric.microsoft.com/DC%20Logicalis
```

AzCopy copia de forma recursiva todo lo que cuelga debajo, sin evaluar extensiones ni tipos de Fabric:

```text
DC Logicalis/
  01 - Create Delta Tables.SynapseNotebook/
  02 - Data Transformation - Business Aggregates.SynapseNotebook/
  AdventureWorksLakehouseGraph.Lakehouse/
  Agente DEMO.LLMPlugin/
  Airplane.Lakehouse/
  CargarDatosLakehouse.Pipeline/
  ...
```

En ADLS queda preservada la estructura relativa bajo el prefijo de destino:

```text
https://<storage>.dfs.core.windows.net/fabric-onelake-backups/
  fabric-workspaces/DC%20Logicalis/daily/2026/07/02/
    01 - Create Delta Tables.SynapseNotebook/
    02 - Data Transformation - Business Aggregates.SynapseNotebook/
    AdventureWorksLakehouseGraph.Lakehouse/
    Airplane.Lakehouse/
    CargarDatosLakehouse.Pipeline/
```

## Contenido del repositorio

```text
config/
  onelake-azcopy-config.sample.json        # Jobs por workspace para AzCopy
infra/
  adls-backup.bicep                        # IaC para ADLS Gen2 destino
  adls-backup.parameters.example.json
docker/
  azcopy-runner.Dockerfile                 # Imagen portable con Bash + jq + AzCopy
scripts/
  deploy-adls.sh                           # Despliega ADLS Gen2 destino
  install-azcopy-linux.sh                  # Instala AzCopy localmente en Linux
  run_onelake_azcopy_backup.sh             # Runner principal en shell script
  upload-config-to-adls.sh                 # Sube config a ADLS si se desea
  validate-config.sh                       # Valida configuracion JSON
tests/
  test_config_schema.py
  test_azcopy_runner.py
```

## Permisos necesarios

AzCopy usa Microsoft Entra ID. El principal que ejecuta AzCopy debe tener permisos en ambos lados.

### Origen: OneLake / Fabric

El usuario, service principal o managed identity que ejecuta AzCopy debe poder leer el workspace de Fabric:

- miembro/contributor/viewer con permisos de lectura adecuados sobre el workspace; o
- OneLake data access roles si el cliente los usa.

Para productivo, se recomienda usar un service principal o managed identity dedicado y concederlo explicitamente en cada workspace a respaldar.

### Destino: ADLS Gen2

El mismo principal debe tener sobre el storage destino:

- `Storage Blob Data Contributor`; y
- ACLs compatibles si el contenedor/directorio usa ACLs POSIX de ADLS Gen2.

La plantilla Bicep permite informar `azcopyPrincipalId` para asignar el rol sobre el storage destino.

## Prerrequisitos del runner

El runner operativo es un shell script y requiere:

- `bash`
- `jq`
- `azcopy` para ejecucion real

En modo plan-only no ejecuta AzCopy, pero si necesita `jq` para leer la configuracion.

## Autenticacion con AzCopy

### Prueba local interactiva

```bash
azcopy login --tenant-id "<tenant-id>"
```

### Service principal

```bash
export AZCOPY_AUTO_LOGIN_TYPE=SPN
export AZCOPY_TENANT_ID="<tenant-id>"
export AZCOPY_SPA_APPLICATION_ID="<app-client-id>"
export AZCOPY_SPA_CLIENT_SECRET="<client-secret>"
```

Tambien se puede usar:

```bash
azcopy login \
  --service-principal \
  --application-id "<app-client-id>" \
  --tenant-id "<tenant-id>"
```

AzCopy leera el secreto desde `AZCOPY_SPA_CLIENT_SECRET`.

### Managed identity

En un host Azure con identidad administrada:

```bash
export AZCOPY_AUTO_LOGIN_TYPE=MSI
```

Para user-assigned managed identity, configurar tambien el client id segun la version de AzCopy y el modo de despliegue.

## Despliegue de ADLS destino

```bash
SUBSCRIPTION_ID="<subscription-id>"
RESOURCE_GROUP="rg-onelake-backup-prod"
LOCATION="westeurope"

az account set --subscription "$SUBSCRIPTION_ID"
cp infra/adls-backup.parameters.example.json infra/adls-backup.parameters.prod.json
```

Edita `infra/adls-backup.parameters.prod.json` y, si aplica, informa:

```json
"azcopyPrincipalId": {
  "value": "<object-id-del-principal-que-ejecuta-azcopy>"
}
```

Despliega:

```bash
./scripts/deploy-adls.sh "$RESOURCE_GROUP" "$LOCATION" infra/adls-backup.parameters.prod.json
```

## Como probar paso a paso

### 1. Instalar AzCopy

Linux:

```bash
./scripts/install-azcopy-linux.sh "$HOME/.local/bin"
export PATH="$HOME/.local/bin:$PATH"
azcopy --version
```

O instalarlo segun la documentacion oficial de Microsoft en Windows/macOS.

### 2. Autenticarse

Para prueba local:

```bash
azcopy login --tenant-id "<tenant-id>"
```

### 3. Probar lectura del workspace OneLake

Primero prueba solo listar. Esto valida permisos y que la URL OneLake es correcta.

```bash
azcopy list "https://onelake.dfs.fabric.microsoft.com/DC%20Logicalis" --running-tally
```

Si el workspace tiene espacios, deben ir URL-encoded (`DC%20Logicalis`). Si hay problemas con nombres, usa el id/referencia estable del workspace en `workspaceReference`.

### 4. Probar escritura en ADLS destino

```bash
azcopy make "https://<storage-account>.dfs.core.windows.net/fabric-onelake-backups"

azcopy copy \
  "./README.md" \
  "https://<storage-account>.dfs.core.windows.net/fabric-onelake-backups/_connectivity-test/README.md" \
  --overwrite=true
```

Si falla, revisar RBAC/ACLs del storage destino.

### 5. Probar un dry-run directo con AzCopy

Este comando no copia datos; muestra lo que AzCopy intentaria transferir.

```bash
azcopy copy \
  "https://onelake.dfs.fabric.microsoft.com/DC%20Logicalis" \
  "https://<storage-account>.dfs.core.windows.net/fabric-onelake-backups/fabric-workspaces/DC%20Logicalis/test-dry-run" \
  --recursive=true \
  --from-to=BlobFSBlobFS \
  --overwrite=true \
  --dry-run
```

### 6. Probar el runner en modo plan-only

El modo por defecto no ejecuta AzCopy; solo imprime el comando que lanzaria y anade `--dry-run`.

```bash
./scripts/validate-config.sh config/onelake-azcopy-config.sample.json

./scripts/run_onelake_azcopy_backup.sh \
  --config config/onelake-azcopy-config.sample.json \
  --job-ids dc-logicalis-workspace-daily \
  --force-run
```

### 7. Probar el runner ejecutando dry-run real

Asegurate de reemplazar `<storage-account>` en la configuracion. Despues ejecuta:

```bash
./scripts/run_onelake_azcopy_backup.sh \
  --config config/onelake-azcopy-config.prod.json \
  --state state/onelake-azcopy-state.prod.json \
  --audit audit/onelake-azcopy-audit.prod.jsonl \
  --job-ids dc-logicalis-workspace-daily \
  --force-run \
  --execute
```

Si `copy.dryRun` esta en `true`, AzCopy se ejecuta con `--dry-run` aunque uses `--execute`.

### 8. Ejecutar copia real

Cambia en el JSON:

```json
"dryRun": false
```

Ejecuta:

```bash
./scripts/run_onelake_azcopy_backup.sh \
  --config config/onelake-azcopy-config.prod.json \
  --state state/onelake-azcopy-state.prod.json \
  --audit audit/onelake-azcopy-audit.prod.jsonl \
  --job-ids dc-logicalis-workspace-daily \
  --force-run \
  --execute
```

El estado queda en JSON:

```bash
cat state/onelake-azcopy-state.prod.json
```

La auditoria queda como JSON Lines:

```bash
cat audit/onelake-azcopy-audit.prod.jsonl
```

## Orquestacion

AzCopy no es un scheduler. Para productivo, elegir uno:

### Opcion A: Azure DevOps scheduled pipeline

- Instalar AzCopy en el agente o usar la imagen Docker.
- Autenticacion con service principal via variables secretas.
- Ejecutar el runner cada 15/30/60 minutos.
- El runner decide si cada workspace esta vencido.

### Opcion B: Azure Container Apps Job

- Construir `docker/azcopy-runner.Dockerfile`.
- Montar configuracion y estado/auditoria en storage persistente, o enviar estado/auditoria a un volumen/artefacto externo.
- Usar managed identity o service principal.

Build local de ejemplo:

```bash
docker build -f docker/azcopy-runner.Dockerfile -t onelake-azcopy-runner:local .
```

Run plan-only:

```bash
docker run --rm onelake-azcopy-runner:local \
  --config /app/config/onelake-azcopy-config.sample.json \
  --job-ids dc-logicalis-workspace-daily \
  --force-run
```

### Opcion C: ADF Custom Activity / Azure Batch

- ADF dispara una Custom Activity en Azure Batch.
- El pool ejecuta el script con AzCopy.
- Estado/auditoria se guardan en un storage compartido.

## Configuracion de schedules

Diario:

```json
"schedule": { "type": "daily", "timeUtc": "02:00" }
```

Semanal:

```json
"schedule": { "type": "weekly", "dayOfWeek": "sunday", "timeUtc": "03:00" }
```

Cada N horas:

```json
"schedule": { "type": "hourly", "intervalHours": 6 }
```

Manual:

```json
"schedule": { "type": "manual" }
```

Los jobs manuales solo se ejecutan con `--force-run` o `forceRun: true` en el job.

## Alcance de copia

El alcance profesional definido para esta entrega es copia completa de la carpeta de workspace. Por eso el JSON de ejemplo no incluye filtros por extension, patron o tipo de item.

El comando generado es deliberadamente simple:

```bash
azcopy copy "https://onelake.dfs.fabric.microsoft.com/<workspace>" "https://<storage>.dfs.core.windows.net/<container>/<prefijo>" --recursive=true --from-to=BlobFSBlobFS
```

Si en el futuro el cliente pidiera exclusiones, se podrian anadir argumentos avanzados de AzCopy, pero no forman parte del flujo base porque el requisito actual es copiar la carpeta del workspace completa.

## Consideraciones importantes

- Probar primero `azcopy list` sobre OneLake. Si no lista, el problema es permisos o URL del workspace.
- Para workspaces con espacios, el runner URL-encodea automaticamente `workspaceReference`.
- Si el workspace cambia de nombre, usar un identificador estable en `workspaceReference`.
- AzCopy copia ficheros/carpetas expuestos por OneLake tal como estan bajo la carpeta del workspace; no identifica ni trata distinto `.Lakehouse`, `.Warehouse`, `.SynapseNotebook`, `.Pipeline`, etc.
- Para datos Delta activos, coordinar ventanas de copia si se requiere consistencia fuerte.
- Para grandes volumenes, ejecutar por workspace y evitar mezclar todos los dominios en un unico job.
- El runner mantiene estado local JSON. En productivo, ubicar `--state` y `--audit` en un path persistente del runner/orquestador.

## Validacion local del repositorio

```bash
./scripts/validate-config.sh config/onelake-azcopy-config.sample.json
python3 -m unittest discover -s tests
python3 -m json.tool config/onelake-azcopy-config.sample.json
python3 -m json.tool infra/adls-backup.parameters.example.json
```
