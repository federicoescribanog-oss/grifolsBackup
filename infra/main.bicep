@description('Azure region for all resources.')
param location string = resourceGroup().location

@description('Short workload name used in resource names.')
param workloadName string = 'onelake-backup'

@description('Environment suffix, for example dev, test, prod.')
param environmentName string = 'prod'

@description('Azure Functions timer expression. Azure Functions NCRONTAB uses six fields: second minute hour day month day-of-week.')
param controllerCron string = '0 */5 * * * *'

@description('Blob container where the backup configuration JSON is stored.')
param configContainerName string = 'onelake-backup-config'

@description('Configuration blob name inside the config container.')
param configBlobName string = 'backup-config.json'

@description('Blob container where OneLake data is copied.')
param backupContainerName string = 'fabric-onelake-backups'

@description('Azure Table name used to persist job state.')
param stateTableName string = 'OneLakeBackupState'

@description('Optional lifecycle retention in days for backup blobs. Set to 0 to disable the policy.')
@minValue(0)
param backupRetentionDays int = 90

var normalizedBaseName = toLower(replace('${workloadName}-${environmentName}', '-', ''))
var uniqueSuffix = uniqueString(resourceGroup().id, workloadName, environmentName)
var functionStorageName = take('${normalizedBaseName}func${uniqueSuffix}', 24)
var backupStorageName = take('${normalizedBaseName}bkp${uniqueSuffix}', 24)
var planName = '${workloadName}-${environmentName}-plan'
var appInsightsName = '${workloadName}-${environmentName}-appi'
var logAnalyticsName = '${workloadName}-${environmentName}-log'
var functionAppName = '${workloadName}-${environmentName}-${uniqueSuffix}'
var storageSuffix = environment().suffixes.storage

resource functionStorage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: functionStorageName
  location: location
  sku: {
    name: 'Standard_LRS'
  }
  kind: 'StorageV2'
  properties: {
    allowBlobPublicAccess: false
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
  }
}

resource backupStorage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: backupStorageName
  location: location
  sku: {
    name: 'Standard_LRS'
  }
  kind: 'StorageV2'
  properties: {
    allowBlobPublicAccess: false
    isHnsEnabled: true
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: backupStorage
  name: 'default'
}

resource configContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: configContainerName
  properties: {
    publicAccess: 'None'
  }
}

resource backupContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: backupContainerName
  properties: {
    publicAccess: 'None'
  }
}

resource tableService 'Microsoft.Storage/storageAccounts/tableServices@2023-05-01' = {
  parent: backupStorage
  name: 'default'
}

resource stateTable 'Microsoft.Storage/storageAccounts/tableServices/tables@2023-05-01' = {
  parent: tableService
  name: stateTableName
}

resource backupLifecycle 'Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01' = if (backupRetentionDays > 0) {
  parent: backupStorage
  name: 'default'
  properties: {
    policy: {
      rules: [
        {
          enabled: true
          name: 'delete-old-onelake-backups'
          type: 'Lifecycle'
          definition: {
            filters: {
              blobTypes: [
                'blockBlob'
              ]
              prefixMatch: [
                backupContainerName
              ]
            }
            actions: {
              baseBlob: {
                delete: {
                  daysAfterModificationGreaterThan: backupRetentionDays
                }
              }
            }
          }
        }
      ]
    }
  }
}

resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: logAnalyticsName
  location: location
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
  }
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: appInsightsName
  location: location
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: logAnalytics.id
  }
}

resource plan 'Microsoft.Web/serverfarms@2023-12-01' = {
  name: planName
  location: location
  sku: {
    name: 'Y1'
    tier: 'Dynamic'
  }
  kind: 'functionapp'
  properties: {
    reserved: true
  }
}

resource functionApp 'Microsoft.Web/sites@2023-12-01' = {
  name: functionAppName
  location: location
  kind: 'functionapp,linux'
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    siteConfig: {
      linuxFxVersion: 'Python|3.11'
      ftpsState: 'Disabled'
      minTlsVersion: '1.2'
      appSettings: [
        {
          name: 'AzureWebJobsStorage'
          value: 'DefaultEndpointsProtocol=https;AccountName=${functionStorage.name};EndpointSuffix=${storageSuffix};AccountKey=${functionStorage.listKeys().keys[0].value}'
        }
        {
          name: 'FUNCTIONS_EXTENSION_VERSION'
          value: '~4'
        }
        {
          name: 'FUNCTIONS_WORKER_RUNTIME'
          value: 'python'
        }
        {
          name: 'AzureWebJobsFeatureFlags'
          value: 'EnableWorkerIndexing'
        }
        {
          name: 'SCM_DO_BUILD_DURING_DEPLOYMENT'
          value: 'true'
        }
        {
          name: 'ENABLE_ORYX_BUILD'
          value: 'true'
        }
        {
          name: 'APPLICATIONINSIGHTS_CONNECTION_STRING'
          value: appInsights.properties.ConnectionString
        }
        {
          name: 'BACKUP_CONTROLLER_CRON'
          value: controllerCron
        }
        {
          name: 'CONFIG_SOURCE'
          value: 'blob'
        }
        {
          name: 'CONFIG_BLOB_ACCOUNT_URL'
          value: 'https://${backupStorage.name}.blob.${storageSuffix}'
        }
        {
          name: 'CONFIG_CONTAINER_NAME'
          value: configContainerName
        }
        {
          name: 'CONFIG_BLOB_NAME'
          value: configBlobName
        }
        {
          name: 'TARGET_BLOB_ACCOUNT_URL'
          value: 'https://${backupStorage.name}.blob.${storageSuffix}'
        }
        {
          name: 'STATE_TABLE_ACCOUNT_URL'
          value: 'https://${backupStorage.name}.table.${storageSuffix}'
        }
        {
          name: 'STATE_TABLE_NAME'
          value: stateTableName
        }
        {
          name: 'ONELAKE_ACCOUNT_URL'
          value: 'https://onelake.dfs.fabric.microsoft.com'
        }
        {
          name: 'LOG_LEVEL'
          value: 'INFO'
        }
      ]
    }
  }
}

var blobDataContributorRoleId = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', 'ba92f5b4-2d11-453d-a403-e96b0029c9fe')
var tableDataContributorRoleId = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3')

resource backupBlobRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(backupStorage.id, functionApp.identity.principalId, blobDataContributorRoleId)
  scope: backupStorage
  properties: {
    roleDefinitionId: blobDataContributorRoleId
    principalId: functionApp.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource backupTableRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(backupStorage.id, functionApp.identity.principalId, tableDataContributorRoleId)
  scope: backupStorage
  properties: {
    roleDefinitionId: tableDataContributorRoleId
    principalId: functionApp.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

output functionAppName string = functionApp.name
output functionPrincipalId string = functionApp.identity.principalId
output backupStorageAccountName string = backupStorage.name
output configContainer string = configContainerName
output configBlobName string = configBlobName
output backupContainer string = backupContainerName
output stateTable string = stateTableName
