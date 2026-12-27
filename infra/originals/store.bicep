param location string
param operatorPrincipalId string
param monthlyBudget int
param budgetStartDate string

resource account 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'storig${uniqueString(resourceGroup().id)}'
  location: location
  kind: 'StorageV2'
  sku: {
    name: 'Standard_LRS'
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
    // 誤って消したときに戻せる期間。氏名を消す求めに応えるときは、
    // この期間が過ぎるまで完全には消えない。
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
  dependsOn: [containers, operator, budget]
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
