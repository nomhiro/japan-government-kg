// 作った版の置き場。原本と違って作り直せるので、1か所(LRS)に置き、ロックも掛けない。
//
//   builds    公開する資産と、合否と件数。GitHubのIDが読む
//   review    伏せた名前、ログ、隔離した物。GitHubのIDには読ませない
//   settings  本人の求めで外す名前。所有者が書き、版づくりは読むだけ
//
// 消した物が残らないように、版の保存も、消した後の復元も有効にしない。
param location string
param operatorPrincipalId string
param builderPrincipalId string

@description('builds だけを読むID')
param readerPrincipalIds array

var blobActions = 'Microsoft.Storage/storageAccounts/blobServices/containers/blobs'
var blobDataReader = '2a2b9908-6ea1-4ae2-8e65-a410df84e7d1'
var blobDataContributor = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'

resource account 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'stkgb${uniqueString(resourceGroup().id)}'
  location: location
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    accessTier: 'Hot'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    allowCrossTenantReplication: false
    defaultToOAuthAuthentication: true
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
  }
}
resource blobs 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: account
  name: 'default'
  properties: {
    isVersioningEnabled: false
    deleteRetentionPolicy: { enabled: false }
    containerDeleteRetentionPolicy: { enabled: false }
  }
}
resource builds 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobs
  name: 'builds'
  properties: { publicAccess: 'None' }
}
resource review 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobs
  name: 'review'
  properties: { publicAccess: 'None' }
}
resource settings 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobs
  name: 'settings'
  properties: { publicAccess: 'None' }
}
resource expire 'Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01' = {
  parent: account
  name: 'default'
  properties: {
    policy: {
      rules: [
        {
          name: 'expire-builds'
          enabled: true
          type: 'Lifecycle'
          definition: {
            filters: { blobTypes: ['blockBlob'], prefixMatch: ['builds/', 'review/'] }
            actions: { baseBlob: { delete: { daysAfterModificationGreaterThan: 90 } } }
          }
        }
      ]
    }
  }
  dependsOn: [blobs]
}

// infra/collector と同じ中身。独自の役割は、作ったリソースグループの中でしか使えない
resource addOnly 'Microsoft.Authorization/roleDefinitions@2022-04-01' = {
  name: guid(resourceGroup().id, 'builds-add-only')
  properties: {
    roleName: 'Builds add only (${uniqueString(resourceGroup().id)})'
    description: '新しいBlobを足すことと、読むことだけができる。上書きも削除もできない'
    type: 'CustomRole'
    assignableScopes: [resourceGroup().id]
    permissions: [{ actions: [], dataActions: ['${blobActions}/read', '${blobActions}/add/action'] }]
  }
}
resource addBuilds 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: builds
  name: guid(builds.id, builderPrincipalId, 'builds-add-only')
  properties: { principalId: builderPrincipalId, principalType: 'ServicePrincipal', roleDefinitionId: addOnly.id }
}
resource addReview 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: review
  name: guid(review.id, builderPrincipalId, 'builds-add-only')
  properties: { principalId: builderPrincipalId, principalType: 'ServicePrincipal', roleDefinitionId: addOnly.id }
}
resource readSettings 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: settings
  name: guid(settings.id, builderPrincipalId, blobDataReader)
  properties: {
    principalId: builderPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobDataReader)
  }
}
resource readBuilds 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for principalId in readerPrincipalIds: {
    scope: builds
    name: guid(builds.id, principalId, blobDataReader)
    properties: {
      principalId: principalId
      principalType: 'ServicePrincipal'
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobDataReader)
    }
  }
]
resource operator 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: account
  name: guid(account.id, operatorPrincipalId, blobDataContributor)
  properties: {
    principalId: operatorPrincipalId
    principalType: 'User'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobDataContributor)
  }
}
output accountName string = account.name
output blobUrl string = account.properties.primaryEndpoints.blob
