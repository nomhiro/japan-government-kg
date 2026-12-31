// 承認の後のジョブのIDが、KGを配るアプリ1つを読み、書けるようにする。
//
// 既製の役割には、秘密の値の読み取りと削除も入っているので使わない。
param appName string
param principalId string

resource app 'Microsoft.App/containerApps@2024-03-01' existing = {
  name: appName
}
resource role 'Microsoft.Authorization/roleDefinitions@2022-04-01' = {
  name: guid(resourceGroup().id, 'update-container-app')
  properties: {
    roleName: 'Container app updater (${uniqueString(resourceGroup().id)})'
    description: 'アプリを読み、書くことだけができる。秘密の値は読めず、削除もできない'
    type: 'CustomRole'
    assignableScopes: [resourceGroup().id]
    permissions: [
      {
        actions: ['Microsoft.App/containerApps/read', 'Microsoft.App/containerApps/write']
        notActions: []
      }
    ]
  }
}
resource assign 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: app
  name: guid(app.id, principalId, 'update-container-app')
  properties: { principalId: principalId, principalType: 'ServicePrincipal', roleDefinitionId: role.id }
}
