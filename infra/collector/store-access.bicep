// ジョブのIDが、原本の置き場に足せるようにする。上書きと削除の権限は渡さない。
//
// このグループには削除のロックがある。割り当てを消すときは、一度ロックを外す。
param accountName string
param principalId string
var blobs = 'Microsoft.Storage/storageAccounts/blobServices/containers/blobs'
resource role 'Microsoft.Authorization/roleDefinitions@2022-04-01' = {
  name: guid(resourceGroup().id, 'originals-add-only')
  properties: {
    roleName: 'Originals add only (${uniqueString(resourceGroup().id)})'
    description: '新しいBlobを足すことと、読むことだけができる。上書きも削除もできない'
    type: 'CustomRole'
    assignableScopes: [resourceGroup().id]
    permissions: [
      {
        actions: []
        dataActions: ['${blobs}/read', '${blobs}/add/action']
      }
    ]
  }
}
resource account 'Microsoft.Storage/storageAccounts@2023-05-01' existing = {
  name: accountName
}
resource service 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' existing = {
  parent: account
  name: 'default'
}
resource containers 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' existing = [
  for name in ['raw', 'ledger']: {
    parent: service
    name: name
  }
]
resource assign 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for (name, i) in ['raw', 'ledger']: {
    scope: containers[i]
    name: guid(account.id, name, principalId, 'originals-add-only')
    properties: {
      principalId: principalId
      principalType: 'ServicePrincipal'
      roleDefinitionId: role.id
    }
  }
]
