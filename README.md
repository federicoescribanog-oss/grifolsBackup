# Backup de Microsoft Fabric OneLake a ADLS Gen2 con Fabric Spark Notebooks

Solución de referencia para respaldar workspaces completos de Microsoft Fabric OneLake hacia ADLS Gen2 usando notebooks Spark de Microsoft Fabric, orquestados por Fabric Data Factory o Azure Data Factory.

El objetivo es replicar de forma automatizada lo que haría un usuario al abrir OneLake Explorer, entrar en un workspace, seleccionar todas las carpetas/items visibles y copiarlas hacia una carpeta de ADLS Gen2.

## Decisión de arquitectura

Para backups completos de OneLake por workspace, la opción recomendada es:

```text
Fabric Data Factory / ADF Pipeline
        |
        v
Fabric Spark Notebook
        |
        +--> JSON de configuracion de jobs
        +--> Estado Delta de ultima ejecucion
        +--> Auditoria Delta por ejecucion
        |
        v
OneLake workspace root
        |
        v
ADLS Gen2 backup account
```

Esta version elimina Azure Functions como motor de copia. El runtime Spark de Fabric queda mas cerca de OneLake, evita timeouts tipicos de funciones serverless y encaja mejor con movimientos masivos de datos lakehouse/notebooks/pipelines/items.

## Que copia exactamente

Cada job se define a nivel de workspace:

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
    "pathTemplate": "abfss://fabric-onelake-backups@<storage-account>.dfs.core.windows.net/fabric-workspaces/{workspace}/daily/{yyyy}/{MM}/{dd}"
  },
  "copy": {
    "overwrite": true,
    "dryRun": false,
    "collectStats": false,
    "includePatterns": [],
    "excludePatterns": []
  }
}
```

Con `source.path` vacio, el notebook lista la raiz del workspace OneLake y copia todo lo que cuelga debajo:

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

En ADLS queda preservada la estructura relativa:

```text
abfss://fabric-onelake-backups@<storage>.dfs.core.windows.net/
  fabric-workspaces/DC Logicalis/daily/2026/06/25/
    01 - Create Delta Tables.SynapseNotebook/
    02 - Data Transformation - Business Aggregates.SynapseNotebook/
    AdventureWorksLakehouseGraph.Lakehouse/
    Agente DEMO.LLMPlugin/
    Airplane.Lakehouse/
    CargarDatosLakehouse.Pipeline/
```

## Contenido del repositorio

```text
config/
  onelake-backup-config.sample.json        # Configuracion de jobs por workspace
infra/
  adls-backup.bicep                        # IaC para ADLS Gen2 destino
  adls-backup.parameters.example.json
notebooks/
  01_onelake_workspace_backup.py           # Fuente legible del notebook principal
  01_onelake_workspace_backup.ipynb        # Notebook importable en Fabric
  02_validate_onelake_workspace_access.py  # Notebook auxiliar de validacion
  02_validate_onelake_workspace_access.ipynb
scripts/
  deploy-adls.sh
  upload-config-to-adls.sh
  validate-config.py
tests/
  test_config_schema.py
  test_notebook_artifacts.py
```

## Notebooks

### 01_onelake_workspace_backup

Notebook principal. Responsabilidades:

1. Leer el JSON de configuracion.
2. Leer el estado Delta de jobs anteriores.
3. Evaluar si cada job esta vencido segun su `schedule`.
4. Construir la ruta OneLake del workspace:

   ```text
   abfss://<workspaceReference>@onelake.dfs.fabric.microsoft.com/<source.path>
   ```

5. Copiar carpetas/items top-level hacia ADLS Gen2.
6. Persistir estado y auditoria en Delta.
7. Fallar la ejecucion si algun job falla y `failOnJobError` esta activo.

Parametros del notebook:

| Parametro | Descripcion |
| --- | --- |
| `configPath` | Ruta del JSON de configuracion. Por defecto `Files/config/onelake-backup-config.json`. |
| `statePath` | Ruta Delta para estado. Puede venir tambien en `settings.statePath`. |
| `auditPath` | Ruta Delta para auditoria. Puede venir tambien en `settings.auditPath`. |
| `jobIds` | Lista opcional separada por comas para ejecutar solo ciertos jobs. |
| `forceRun` | Si es `true`, ignora periodicidad y ejecuta jobs seleccionados. |
| `failOnJobError` | Si es `true`, el notebook falla si falla algun job. |
| `runAsOfUtc` | Timestamp UTC opcional para replay/testing. |

### 02_validate_onelake_workspace_access

Notebook auxiliar para validar permisos antes de activar backups. Lista los top-level entries de cada workspace configurado.

## Configuracion

Archivo ejemplo: `config/onelake-backup-config.sample.json`.

### Campos principales

- `settings.statePath`: ruta Delta donde se guarda el ultimo estado por job.
- `settings.auditPath`: ruta Delta append-only con cada ejecucion.
- `jobs[].id`: identificador unico del job.
- `jobs[].enabled`: permite activar/desactivar un workspace sin tocar codigo.
- `jobs[].schedule`: periodicidad declarativa.
- `jobs[].source.workspace`: nombre descriptivo del workspace.
- `jobs[].source.workspaceReference`: identificador usado en la URI OneLake. Puede ser nombre o id del workspace. Para entornos productivos se recomienda usar id si hay espacios, renombres o caracteres especiales.
- `jobs[].source.workspaceAlias`: nombre de carpeta usado en ADLS destino.
- `jobs[].source.path`: ruta opcional dentro del workspace. Vacio significa workspace completo.
- `jobs[].destination.pathTemplate`: ruta ADLS destino. Debe empezar por `abfss://`.
- `jobs[].copy.overwrite`: borra/reemplaza el destino del item antes de copiar.
- `jobs[].copy.dryRun`: evalua/lista sin copiar.
- `jobs[].copy.collectStats`: calcula numero de ficheros/bytes. Util para auditoria, pero en workspaces muy grandes puede encarecer la ejecucion.
- `jobs[].copy.includePatterns` y `excludePatterns`: expresiones regulares sobre ruta relativa. Si se usan filtros, el notebook copia fichero a fichero; sin filtros, copia recursivamente por carpetas/items top-level para mayor rendimiento.

### Schedules soportados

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

Los jobs manuales solo se ejecutan con `forceRun=true` o marcando `forceRun` en el job.

## Despliegue paso a paso

### 1. Desplegar ADLS Gen2 destino

```bash
SUBSCRIPTION_ID="<subscription-id>"
RESOURCE_GROUP="rg-onelake-backup-prod"
LOCATION="westeurope"

az account set --subscription "$SUBSCRIPTION_ID"
cp infra/adls-backup.parameters.example.json infra/adls-backup.parameters.prod.json
./scripts/deploy-adls.sh "$RESOURCE_GROUP" "$LOCATION" infra/adls-backup.parameters.prod.json
```

La plantilla crea:

- storage account con `isHnsEnabled: true`;
- contenedor de backups;
- contenedor de configuracion;
- contenedor opcional de auditoria externa;
- lifecycle policy de retencion;
- RBAC opcional para el principal de Fabric si se informa `fabricPrincipalId`.

### 2. Conceder permisos

El identity/principal que ejecuta el notebook en Fabric debe tener:

- lectura sobre los workspaces OneLake origen;
- escritura sobre el ADLS Gen2 destino.

En Fabric:

1. Agrega la identidad adecuada como miembro/contributor del workspace origen, o usa OneLake data access roles si aplica.
2. Configura la conexion/credential hacia ADLS Gen2.
3. En Azure, asigna `Storage Blob Data Contributor` sobre el storage destino al principal usado por Fabric.

### 3. Importar notebooks en Fabric

Importa en el workspace Fabric:

- `notebooks/01_onelake_workspace_backup.ipynb`
- `notebooks/02_validate_onelake_workspace_access.ipynb`

Adjunta ambos notebooks a un Lakehouse operativo donde se guardaran por defecto:

```text
Files/config/onelake-backup-config.json
Files/onelake_backup/state
Files/onelake_backup/audit
```

Tambien puedes guardar el JSON en ADLS y pasar su ruta `abfss://...` mediante `configPath`.

### 4. Preparar configuracion

```bash
cp config/onelake-backup-config.sample.json config/onelake-backup-config.prod.json
```

Reemplaza `<storage-account>` y ajusta workspaces, schedules y aliases.

Si vas a guardar el JSON en ADLS:

```bash
./scripts/upload-config-to-adls.sh   "<storage-account>"   "fabric-onelake-config"   config/onelake-backup-config.prod.json   onelake-backup-config.json
```

Si prefieres guardarlo en el Lakehouse operativo de Fabric, subelo a:

```text
Files/config/onelake-backup-config.json
```

### 5. Validar acceso

Ejecuta `02_validate_onelake_workspace_access` con el mismo `configPath`. Debe listar carpetas/items top-level de cada workspace.

### 6. Orquestar con Pipeline

Crea un pipeline de Fabric Data Factory o ADF con:

1. Trigger periodico, por ejemplo cada 15 minutos o cada hora.
2. Actividad Notebook apuntando a `01_onelake_workspace_backup`.
3. Parametros:

```json
{
  "configPath": "Files/config/onelake-backup-config.json",
  "statePath": "Files/onelake_backup/state",
  "auditPath": "Files/onelake_backup/audit",
  "jobIds": "",
  "forceRun": false,
  "failOnJobError": true
}
```

Aunque el pipeline se ejecute con frecuencia alta, cada job decide internamente si toca ejecutarse segun `schedule` y el ultimo `last_success_utc` en estado Delta.

## Operacion

### Activar/desactivar workspace

Cambiar:

```json
"enabled": false
```

### Ejecutar backup inmediato

Opcion 1: pasar `forceRun=true` desde el pipeline.

Opcion 2: limitar a un job:

```json
"jobIds": "dc-logicalis-workspace-daily"
```

### Dry run

Cambiar temporalmente:

```json
"dryRun": true
```

El notebook recorrera/listara sin copiar y escribira auditoria con status `DryRun`.

### Estado y auditoria

Estado actual por job:

```python
spark.read.format("delta").load("Files/onelake_backup/state").display()
```

Auditoria historica:

```python
spark.read.format("delta").load("Files/onelake_backup/audit").orderBy("finished_utc", ascending=False).display()
```

## Consideraciones de rendimiento

- Sin filtros, el notebook copia cada carpeta/item top-level de forma recursiva usando `mssparkutils.fs.cp`. Es el modo recomendado para copiar todo el workspace.
- Con filtros include/exclude, el notebook debe enumerar ficheros y copiar fichero a fichero. Usarlo solo cuando sea necesario.
- `collectStats=true` enumera ficheros para calcular conteos/bytes. En workspaces muy grandes puede aumentar la duracion.
- Para workspaces enormes, crear jobs separados por workspace y ventanas distintas reduce el riesgo operativo.
- Para consistencia de datos transaccionales Delta, coordinar ventanas de copia con cargas críticas o complementar con politicas de snapshot/restore propias del dominio.

## Limitaciones

- La solucion copia ficheros/carpetas. No interpreta semanticamente pipelines/notebooks ni versiona definiciones via APIs de Fabric; copia lo expuesto en OneLake.
- Los permisos de Fabric/OneLake se configuran fuera de Bicep.
- La ruta `workspaceReference` debe ser resoluble por OneLake. En productivo se recomienda usar id o referencia estable del workspace.
- Si el workspace se modifica mientras se copia, el backup representa una vista operacional durante la ejecucion, no un snapshot transaccional global.

## Validacion local del repositorio

```bash
python3 scripts/validate-config.py config/onelake-backup-config.sample.json
python3 -m unittest discover -s tests
python3 -m py_compile notebooks/01_onelake_workspace_backup.py notebooks/02_validate_onelake_workspace_access.py
```
