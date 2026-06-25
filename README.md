# Backup de Microsoft Fabric OneLake a Azure Blob Storage

Solución de referencia para respaldar contenido de Microsoft Fabric OneLake hacia Azure Blob Storage mediante código, simulando el caso operativo de abrir OneLake Explorer, entrar en un workspace y copiar todas las carpetas visibles hacia ADLS/Blob Storage, pero de forma automatizada, auditable y escalable.

La solución está pensada para ser entregada por consultoría: incluye aplicación Azure Functions, configuración externa por JSON, estado persistido, infraestructura como código en Bicep, scripts de despliegue y pruebas unitarias.

## Capacidades incluidas

- Copia desde OneLake usando el endpoint compatible con ADLS Gen2: `https://onelake.dfs.fabric.microsoft.com`.
- Copia hacia ADLS Gen2 / Azure Blob Storage con namespace jerárquico, preservando estructura relativa de carpetas bajo cada workspace.
- Configuración de múltiples jobs por JSON:
  - workspace de Fabric a copiar completo;
  - ruta opcional dentro del workspace si se quiere acotar el alcance;
  - compatibilidad opcional con item/lakehouse concreto para casos puntuales;
  - periodicidad por cron por workspace;
  - filtros `includePatterns` y `excludePatterns`;
  - prefijo de destino con placeholders de fecha;
  - concurrencia, overwrite, skip de ficheros no modificados y dry-run.
- Estado por job en Azure Table Storage: último intento, último éxito, métricas y último error.
- Identidad administrada de Azure Functions, sin secretos de storage en el código.
- Observabilidad con Application Insights y Log Analytics.
- IaC con Bicep para crear Function App, Storage ADLS Gen2 de backup, contenedores, tabla, lifecycle policy y RBAC.

## Arquitectura

```text
+-----------------------------+        +-------------------------------+
| Azure Functions Timer       |        | Config JSON en Blob Storage   |
| onelake_backup_controller   | -----> | onelake-backup-config         |
+-------------+---------------+        +-------------------------------+
              |
              v
+-----------------------------+        +-------------------------------+
| Scheduler por job           | -----> | Azure Table Storage           |
| cron + estado de ejecución  |        | OneLakeBackupState            |
+-------------+---------------+        +-------------------------------+
              |
              v
+-----------------------------+        +-------------------------------+
| OneLake ADLS Gen2 API       | -----> | Azure Blob Storage            |
| dfs.fabric.microsoft.com    |        | fabric-onelake-backups        |
+-----------------------------+        +-------------------------------+
```

El Timer Trigger despierta cada pocos minutos (`BACKUP_CONTROLLER_CRON`) y evalúa si cada job está vencido según su propio `schedule`. Esto permite manejar periodicidades distintas sin desplegar una Function por workspace.

## Estructura del repositorio

```text
config/
  backup-config.sample.json       # Ejemplo de configuración de jobs
function_app/
  function_app.py                 # Azure Function Timer Trigger
  host.json
  requirements.txt
  local.settings.sample.json
  onelake_backup/
    config.py                     # Carga de configuración desde archivo o Blob
    engine.py                     # Motor de copia OneLake -> Blob
    models.py                     # Modelos y validación de configuración
    scheduler.py                  # Evaluación de cron por job
    state.py                      # Estado en Azure Table Storage
infra/
  main.bicep                      # Infraestructura como código
  main.parameters.example.json
scripts/
  deploy-infra.sh
  upload-config.sh
  publish-function.sh
tests/
  test_config_and_scheduler.py
  test_engine_helpers.py
```

## Prerrequisitos

- Azure CLI autenticado (`az login`).
- Permisos para crear recursos en la suscripción de Azure.
- Azure Functions Core Tools v4.
- Python 3.11 para desarrollo local.
- Acceso al tenant de Microsoft Fabric.
- Permisos administrativos o de workspace en Fabric para conceder acceso a la identidad administrada de la Function App.

## Seguridad y permisos

### Azure

La IaC crea la cuenta de backup como ADLS Gen2 (`isHnsEnabled: true`) y asigna a la identidad administrada de la Function App estos roles sobre el Storage de backup:

- `Storage Blob Data Contributor`: leer configuración y escribir backups.
- `Storage Table Data Contributor`: leer/escribir estado de jobs.

### Microsoft Fabric / OneLake

El acceso a OneLake debe concederse en Fabric a la identidad administrada de la Function App. Tras desplegar la infraestructura, toma el output `functionPrincipalId` y concede permisos en cada workspace que se quiera respaldar.

Opciones habituales, según el modelo de gobierno del cliente:

1. Añadir la identidad administrada como miembro/contributor del workspace de Fabric.
2. Usar OneLake data access roles si están habilitados y el cliente quiere permisos más granulares.
3. Para entornos regulados, crear un workspace dedicado de servicio y auditar explícitamente cada workspace permitido.

La solución no almacena secretos de Fabric ni claves de Storage en el código.

## Configuración de backups

El archivo `config/backup-config.sample.json` muestra el formato completo.

Ejemplo reducido para copiar un workspace completo como el de la imagen (`DC Logicalis`):

```json
{
  "jobs": [
    {
      "id": "dc-logicalis-workspace-daily",
      "enabled": true,
      "schedule": "0 2 * * *",
      "source": {
        "workspace": "DC Logicalis",
        "path": "",
        "recursive": true,
        "excludePatterns": ["(^|/)tmp/", "(^|/)__temporary/"]
      },
      "destination": {
        "container": "fabric-onelake-backups",
        "prefix": "fabric-workspaces/{workspace}/daily/{yyyy}/{MM}/{dd}"
      },
      "options": {
        "overwrite": true,
        "skipUnchanged": true,
        "maxWorkers": 16,
        "dryRun": false
      }
    }
  ]
}
```

Con `source.path` vacío, la copia arranca en la raíz del workspace OneLake. Por tanto, se copian carpetas como `*.Lakehouse`, `*.SynapseNotebook`, `*.Pipeline`, `*.DataflowFabric` y cualquier otro item/carpeta que aparezca bajo ese workspace, preservando la ruta relativa en el destino.

### Campos principales

- `id`: identificador único del job. Se usa también como clave de estado.
- `enabled`: permite activar/desactivar copias sin redeploy.
- `schedule`: cron estándar de 5 campos (`minuto hora día mes día-semana`) o 6 campos con segundos al inicio.
- `source.workspace`: nombre o identificador del workspace OneLake accesible por ADLS Gen2. Es el campo principal del backup.
- `source.path`: ruta opcional dentro del workspace. Si está vacío (`""`), se copia todo el workspace desde la raíz.
- `source.item`: opcional. Solo se usa si se quiere copiar un item concreto, por ejemplo un lakehouse específico, manteniendo compatibilidad con escenarios más acotados.
- `source.itemType`: opcional. Tipo Fabric del item cuando se informa `source.item`, normalmente `Lakehouse`.
- `includePatterns` / `excludePatterns`: expresiones regulares aplicadas sobre la ruta relativa bajo el workspace o bajo el scope configurado.
- `destination.container`: contenedor Blob destino.
- `destination.prefix`: prefijo destino. Soporta placeholders:
  - `{workspace}`
  - `{item}`
  - `{item_type}`
  - `{job_id}`
  - `{yyyy}`, `{MM}`, `{dd}`, `{HH}`, `{mm}`
  - `{run_id}` con formato `YYYYMMDDTHHMMSSZ`
- `options.overwrite`: si es `false`, no sobrescribe blobs existentes.
- `options.skipUnchanged`: si es `true`, evita copiar ficheros cuyo tamaño y metadatos OneLake no hayan cambiado.
- `options.maxWorkers`: paralelismo de copia por job.
- `options.dryRun`: lista y cuenta ficheros sin copiarlos.

## Despliegue paso a paso

### 1. Preparar variables

```bash
SUBSCRIPTION_ID="<subscription-id>"
RESOURCE_GROUP="rg-onelake-backup-prod"
LOCATION="westeurope"

az account set --subscription "$SUBSCRIPTION_ID"
```

### 2. Revisar parámetros de IaC

Copia y ajusta el ejemplo:

```bash
cp infra/main.parameters.example.json infra/main.parameters.prod.json
```

Ajusta `location`, `environmentName`, `controllerCron` y `backupRetentionDays` según el entorno.

`controllerCron` usa NCRONTAB de Azure Functions con 6 campos. El valor por defecto `0 */5 * * * *` ejecuta el controlador cada 5 minutos. Cada job decide si le toca ejecutarse con su propio `schedule`.

### 3. Desplegar infraestructura

```bash
./scripts/deploy-infra.sh "$RESOURCE_GROUP" "$LOCATION" infra/main.parameters.prod.json
```

También puedes ejecutar directamente:

```bash
az group create --name "$RESOURCE_GROUP" --location "$LOCATION"
az deployment group create   --resource-group "$RESOURCE_GROUP"   --template-file infra/main.bicep   --parameters @infra/main.parameters.prod.json
```

Guarda los outputs del despliegue:

```bash
az deployment group show   --resource-group "$RESOURCE_GROUP"   --name main   --query properties.outputs
```

Necesitarás especialmente:

- `functionAppName`
- `functionPrincipalId`
- `backupStorageAccountName`
- `configContainer`

### 4. Conceder permisos en Fabric

En Microsoft Fabric, concede a la identidad administrada (`functionPrincipalId`) acceso a cada workspace configurado en el JSON.

Validación mínima esperada:

- La identidad puede listar la raíz del workspace en OneLake.
- La identidad puede leer todas las carpetas/items bajo ese workspace, por ejemplo `AdventureWorksLakehouse.Lakehouse`, `Notebook 1.SynapseNotebook` o `CargarDatosLakehouse.Pipeline`.
- Si se configura un scope más acotado, puede leer la ruta indicada en `source.path` o `item.itemType/path`.

### 5. Preparar y subir configuración

Edita una copia del archivo de ejemplo:

```bash
cp config/backup-config.sample.json config/backup-config.prod.json
```

Sube el JSON al contenedor de configuración creado por IaC:

```bash
BACKUP_STORAGE="<output backupStorageAccountName>"
CONFIG_CONTAINER="<output configContainer>"

./scripts/upload-config.sh "$BACKUP_STORAGE" "$CONFIG_CONTAINER" config/backup-config.prod.json
```

### 6. Publicar código de Azure Functions

```bash
FUNCTION_APP_NAME="<output functionAppName>"
./scripts/publish-function.sh "$FUNCTION_APP_NAME"
```

### 7. Validar ejecución

Puedes esperar al siguiente tick del Timer Trigger o lanzar una ejecución desde Azure Portal.

Comprobaciones:

```bash
az storage blob list   --account-name "$BACKUP_STORAGE"   --container-name fabric-onelake-backups   --auth-mode login   --num-results 10   --output table

az storage entity query   --account-name "$BACKUP_STORAGE"   --table-name OneLakeBackupState   --auth-mode login   --output table
```

En Application Insights, filtra logs por `Backup job <id>` para revisar métricas y errores.

## Desarrollo local

```bash
cd function_app
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp local.settings.sample.json local.settings.json
```

Para cargar configuración desde archivo local, usa:

```json
"CONFIG_SOURCE": "file",
"CONFIG_FILE_PATH": "../config/backup-config.sample.json"
```

Después ejecuta:

```bash
func start
```

Para acceso local a Azure/Fabric, usa `az login` y asegúrate de que tu usuario tenga permisos equivalentes sobre Storage y Fabric.

## Operación

### Cambiar periodicidad o scope

1. Edita el JSON de configuración.
2. Sube el archivo al contenedor de configuración.
3. No hace falta redeploy de código.

Ejemplos:

- Desactivar un workspace: `"enabled": false`.
- Copiar workspace completo: deja `source.path` como `""` y no informes `source.item`.
- Copiar solo una subcarpeta del workspace: informa `source.path`, por ejemplo `AdventureWorksLakehouse.Lakehouse/Files`.
- Backup semanal: `"schedule": "0 3 * * 0"`.
- Snapshot diario por fecha: usa prefijo `daily/{yyyy}/{MM}/{dd}`.
- Última copia sobrescrita: usa un prefijo fijo y `overwrite: true`.

### Reintentos

Si un job falla, queda marcado como `Failed` en Table Storage. Mientras el último éxito sea anterior a la ventana programada, el controlador volverá a intentarlo en próximos ticks.

### Retención

La IaC incluye una lifecycle policy opcional (`backupRetentionDays`) sobre el contenedor de backups. Ajusta el valor según la política de retención del cliente.

### Observabilidad recomendada

Crear alertas de Azure Monitor para:

- errores de la Function App;
- ejecuciones fallidas del Timer Trigger;
- ausencia de `last_success_utc` reciente para jobs críticos;
- crecimiento anómalo de blobs o costes de Storage.

## Consideraciones de escalabilidad

- `maxWorkers` controla concurrencia por job. Incrementarlo acelera copias pero aumenta presión sobre OneLake, Storage y red.
- Para volúmenes muy grandes, separar jobs por workspace o carpeta reduce blast radius y facilita reintentos.
- `skipUnchanged` evita recopiados innecesarios comparando tamaño y metadatos de origen persistidos en el blob.
- Para RPOs diferentes, usa schedules distintos por job.
- Para aislar áreas críticas, despliega una instancia por dominio o entorno y asigna permisos mínimos en Fabric.

## Recuperación

Los datos se almacenan en Blob Storage bajo el prefijo configurado. Para restaurar:

1. Identifica el prefijo correspondiente al workspace/fecha.
2. Descarga o copia los blobs hacia el destino requerido.
3. Si se restaura hacia OneLake, usa herramientas compatibles con ADLS Gen2, AzCopy o pipelines de Fabric, respetando la estructura relativa.

Ejemplo de descarga:

```bash
az storage blob download-batch   --account-name "$BACKUP_STORAGE"   --source fabric-onelake-backups   --destination ./restore   --pattern "fabric-workspaces/DC Logicalis/daily/2026/06/04/*"   --auth-mode login
```

## Limitaciones conocidas

- La concesión de permisos en Fabric/OneLake debe realizarse fuera de ARM/Bicep.
- La solución copia ficheros y carpetas; no interpreta semántica Delta más allá de copiar los archivos existentes.
- La preservación de timestamps del origen se guarda como metadata del blob (`onelake_last_modified_utc`), no como `Last-Modified` nativo del blob.
- La consistencia del backup depende de la estabilidad de los ficheros mientras se ejecuta la copia. Para cargas críticas, coordinar ventanas de escritura o snapshots lógicos.
