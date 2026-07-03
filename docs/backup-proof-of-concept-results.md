# Resultados Prueba de Concepto — OneLake Backup a ADLS Gen2

**Fecha de ejecución:** 2026-07-01  
**Ejecutado por:** Diego Sánchez Cañamero

---

## Entorno

| Parámetro | Valor |
|---|---|
| Workspace Fabric | DC Logicalis |
| Workspace ID | 86884344-af16-4e78-b456-1a18af966811 |
| Lakehouse | lh_demo_onelake_to_sa |
| Lakehouse ID | 1b3eac18-e011-4784-82e0-0b7ab9495445 |
| Capacity Fabric | 8 SKUs |
| Storage destino | onelakebackupstoragehns |
| Tipo de storage | Azure Data Lake Storage Gen2 (HNS habilitado) |
| Contenedor destino | onelake-backup-spark |
| Ruta destino | `abfss://onelake-backup-spark@onelakebackupstoragehns.dfs.core.windows.net/fabric-workspaces/dc-logicalis/daily/2026/07/01` |

---

## Contenido respaldado

| Tabla | Tamaño | Ficheros físicos |
|---|---|---|
| bronze_nyc_taxi | 45.17 GiB | 72 |
| silver_nyc_taxi | 47.44 GiB | 72 |
| gold_nyc_taxi | ~0 GiB | 1 |
| **Total** | **92.60 GiB (99.44 GB)** | **355 ficheros** |

> El tamaño calculado mediante `DESCRIBE DETAIL` coincide al 100% con el volumen detectado por el proceso de backup, validando la correcta medición del volumen.

---

## Resultado de la ejecución

| Parámetro | Valor |
|---|---|
| Job ID | dc-logicalis-nyc-taxi-tables-manual |
| Estado | ✅ Succeeded |
| Modo | Copia real (`dryRun: false`) |
| Ficheros descubiertos | 355 |
| Tablas (items) copiados | 3 |
| Bytes copiados | 99.442.526.701 bytes |
| Volumen copiado | 99.44 GB / 92.60 GiB |
| Duración | 1.083 segundos |
| Tiempo total | 18 min 3 seg |

---

## Rendimiento

| Métrica | Valor |
|---|---|
| Velocidad media | ~91.8 MB/s |
| Throughput | ~0.092 GB/s |
| Ficheros por segundo | ~0.33 ficheros/s |
| Capacity utilizada | 8 SKUs (F8) |

---

## Configuración del job

```json
{
  "id": "dc-logicalis-nyc-taxi-tables-manual",
  "schedule": { "type": "manual" },
  "source": {
    "workspace": "DC Logicalis",
    "workspaceReference": "86884344-af16-4e78-b456-1a18af966811",
    "path": "1b3eac18-e011-4784-82e0-0b7ab9495445/Tables/dbo"
  },
  "destination": {
    "pathTemplate": "abfss://onelake-backup-spark@onelakebackupstoragehns.dfs.core.windows.net/fabric-workspaces/{workspace}/daily/{yyyy}/{MM}/{dd}"
  },
  "copy": {
    "overwrite": true,
    "dryRun": false,
    "collectStats": true
  }
}
```

---

## Proyección de escalado

Basado en los 91.8 MB/s medidos con capacity F8 y ejecución secuencial de jobs:

| Escenario | Volumen total | Tiempo estimado (secuencial) | Tiempo estimado (paralelo por WS) |
|---|---|---|---|
| 1 WS × 1 TB | 1 TB | ~3h 05m | ~3h 05m |
| 5 WS × 1 TB | 5 TB | ~15h 25m ❌ | ~3h 05m ✅ |
| 5 WS × 3 TB | 15 TB | ~46h ❌ | ~9h 15m ⚠️ |
| 5 WS × 5 TB | 25 TB | ~75h ❌ | ~15h 25m ⚠️ |

> **Nota:** La paralelización por workspace se consigue lanzando una Notebook Activity por workspace en la pipeline de Fabric Data Factory, pasando `jobIds` como parámetro. No requiere cambios en el código del notebook.

---

## Incidencias durante la prueba

| Incidencia | Causa | Resolución |
|---|---|---|
| `FileNotFoundException` en config | Nombre del fichero config no coincidía con `configPath` | Actualizar `configPath` al nombre real del fichero |
| `EndpointUnsupportedAccountFeatures` (409) | Storage sin HNS + Soft Delete activo incompatible con endpoint DFS | Crear nuevo storage con HNS habilitado (`onelakebackupstoragehns`) |
| `AuthorizationPermissionMismatch` (403) | Identidad sin permisos de escritura en ADLS | Asignar rol `Storage Blob Data Contributor` en Azure IAM |
| `UnsupportedHeader` (400) | Storage original sin Hierarchical Namespace (HNS) | Crear nuevo storage ADLS Gen2 con HNS desde el principio |
| `FilesystemNotFound` (404) | Contenedor `onelake-backup-spark` no creado en el nuevo storage | Crear el contenedor manualmente en Azure Portal |

---

## Conclusiones

1. **El notebook es funcional y preciso** — la medición de volumen coincide al 100% con `DESCRIBE DETAIL`.
2. **El rendimiento es sólido** — 91.8 MB/s sostenidos con F8 para una copia de ~93 GiB en 18 minutos.
3. **El storage destino debe ser ADLS Gen2 con HNS habilitado** desde la creación — no es configurable a posteriori.
4. **Para el escenario objetivo (5 WS en crecimiento, 1-5 TB por WS)** la ejecución secuencial no es viable; se requiere paralelización por workspace desde la pipeline.
5. **El soft delete de blobs es compatible con HNS** — puede activarse en el storage destino sin afectar al proceso.
