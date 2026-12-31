// 承認の後のジョブのIDが、KGのイメージを送れるようにする。レジストリ全体に送れる。
param registryName string
param principalId string
var acrPush = '8311e382-0749-4cb8-b61a-304f252e45ec'
resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = {
  name: registryName
}
resource push 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: registry
  name: guid(registry.id, principalId, acrPush)
  properties: {
    principalId: principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', acrPush)
  }
}
