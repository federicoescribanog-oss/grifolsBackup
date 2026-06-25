@description('Azure region for the ADLS Gen2 backup account.')
param location string = resourceGroup().location

@description('Short workload name used for resource names.')
param workloadName string = 'onelake-backup'

@description('Environment suffix, for example dev, test, prod.')
param environmentName string = 'prod'

@description('Container where OneLake backup snapshots are stored.')
param backupContainerName string = 'fabric-onelake-backups'

@description('Container where the JSON configuration can be stored if you do not store it in a Fabric lakehouse.')
param configContainerName string = 'fabric-onelake-config'

@description('Container for optional exported audit/state data outside Fabric.')
param auditContainerName string = 'fabric-onelake-audit'

@description('Optional Microsoft Entra principal id used by Fabric workspace identity, service principal, or managed identity. Leave empty to skip RBAC assignment.')
param fabricPrincipalId string = ''

@description('Backup retention in days for lifecycle policy. Set to 0 to disable deletion policy.')
@minValue(0)
param backupRetentionDays int = 90

var normalizedBaseName = toLower(replace('${workloadName}${environmentName}', '-', ''))
var storageAccountName = take('${normalizedBaseName}${uniqueString(resourceGroup().id, workloadName, environmentName)}', 24)
var blobDataContributorRoleId = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', 'ba92f5b4-2d11-453d-a403-e96b0029c9fe')

resource backupStorage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageAccountName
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

resource backupContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: backupContainerName
  properties: {
    publicAccess: 'None'
  }
}

resource configContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: configContainerName
  properties: {
    publicAccess: 'None'
  }
}

resource auditContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: auditContainerName
  properties: {
    publicAccess: 'None'
  }
}

resource backupLifecycle 'Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01' = if (backupRetentionDays > 0) {
  parent: backupStorage
  name: 'default'
  properties: {
    policy: {
      rules: [
        {
          enabled: true
          name: 'delete-old-onelake-backup-snapshots'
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

resource fabricStorageRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(fabricPrincipalId)) {
  name: guid(backupStorage.id, fabricPrincipalId, blobDataContributorRoleId)
  scope: backupStorage
  properties: {
    roleDefinitionId: blobDataContributorRoleId
    principalId: fabricPrincipalId
    principalType: 'ServicePrincipal'
  }
}

output storageAccountName string = backupStorage.name
output backupContainerName string = backupContainerName
output configContainerName string = configContainerName
output auditContainerName string = auditContainerName
output backupContainerUrl string = 'abfss://${backupContainerName}@${backupStorage.name}.dfs.${environment().suffixes.storage}'
output configContainerUrl string = 'abfss://${configContainerName}@${backupStorage.name}.dfs.${environment().suffixes.storage}'
output auditContainerUrl string = 'abfss://${auditContainerName}@${backupStorage.name}.dfs.${environment().suffixes.storage}'
