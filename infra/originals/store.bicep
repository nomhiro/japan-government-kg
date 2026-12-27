param location string
param operatorPrincipalId string
param monthlyBudget int
param budgetStartDate string

resource account 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'storig${uniqueString(resourceGroup().id)}'
  location: location
  kind: 'StorageV2'
  sku: {
    // 東日本と西日本の2か所に置く(裁定B126)。消した操作も西日本へ伝わる。
    name: 'Standard_GRS'
  }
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
    isVersioningEnabled: true
    // 旧い版を消した後に、戻せる期間。下の `expireOldVersions` と合わせて、
    // 消した物は約1か月で完全に消える。
    deleteRetentionPolicy: {
      enabled: true
      days: 30
    }
    containerDeleteRetentionPolicy: {
      enabled: true
      days: 30
    }
  }
}

// **これが無いと、消した物が期限なく残る。** 版の保存が有効だと、削除は
// 「いまの版」を「旧い版」に変えるだけで、旧い版には復元期間の期限が
// 掛からない。氏名を消す求めに応えられなくなる。
resource expireOldVersions 'Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01' = {
  parent: account
  name: 'default'
  properties: {
    policy: {
      rules: [
        {
          name: 'expire-old-versions'
          enabled: true
          type: 'Lifecycle'
          definition: {
            filters: {
              blobTypes: ['blockBlob']
            }
            actions: {
              version: {
                delete: {
                  daysAfterCreationGreaterThan: 1
                }
              }
            }
          }
        }
      ]
    }
  }
  dependsOn: [blobs]
}

// raw: 原本(名前は中身のsha256)。ledger: 台帳(1回の実行が1ファイル)。
resource containers 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = [
  for name in ['raw', 'ledger']: {
    parent: blobs
    name: name
    properties: {
      publicAccess: 'None'
    }
  }
]

// Storage Blob Data Contributor
var blobDataContributor = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'

resource operator 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: account
  name: guid(account.id, operatorPrincipalId, blobDataContributor)
  properties: {
    principalId: operatorPrincipalId
    principalType: 'User'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobDataContributor)
  }
}

resource lock 'Microsoft.Authorization/locks@2020-05-01' = {
  name: 'keep-originals'
  properties: {
    level: 'CanNotDelete'
    notes: '原本は取り直せない。消すときは、写しがあることを確かめてから外す。'
  }
  dependsOn: [containers, operator, budget, expireOldVersions]
}

resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: 'originals-monthly'
  properties: {
    category: 'Cost'
    amount: monthlyBudget
    timeGrain: 'Monthly'
    timePeriod: {
      startDate: budgetStartDate
    }
    notifications: {
      actual50: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 50
        thresholdType: 'Actual'
        contactEmails: []
        contactRoles: ['Owner']
      }
      actual100: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 100
        thresholdType: 'Actual'
        contactEmails: []
        contactRoles: ['Owner']
      }
    }
  }
}

output storageAccountName string = account.name
