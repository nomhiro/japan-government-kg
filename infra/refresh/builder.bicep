// 版を作るコンテナと、取得のジョブがそれを起動する権限。
//
// CPU・メモリ・restartPolicy を変えるときは、先にコンテナグループを消す。
param location string
param name string
param image string
param registryServer string
param identityId string
param identityClientId string
param originalsUrl string
param buildsUrl string
param starterPrincipalId string

resource group 'Microsoft.ContainerInstance/containerGroups@2023-05-01' = {
  name: name
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identityId}': {} }
  }
  properties: {
    osType: 'Linux'
    sku: 'Standard'
    restartPolicy: 'Never'
    imageRegistryCredentials: [{ server: registryServer, identity: identityId }]
    containers: [
      {
        name: 'build'
        properties: {
          image: image
          resources: { requests: { cpu: 4, memoryInGB: 16 } }
          environmentVariables: [
            { name: 'AZURE_CLIENT_ID', value: identityClientId }
            { name: 'ORIGINALS_ACCOUNT_URL', value: originalsUrl }
            { name: 'BUILDS_ACCOUNT_URL', value: buildsUrl }
          ]
        }
      }
    ]
  }
}

// 定義は変えられない。中で命令を動かすこともできない
resource startOnly 'Microsoft.Authorization/roleDefinitions@2022-04-01' = {
  name: guid(resourceGroup().id, 'start-container-group')
  properties: {
    roleName: 'Container group starter (${uniqueString(resourceGroup().id)})'
    description: 'コンテナグループを読み、起動し、止めることだけができる'
    type: 'CustomRole'
    assignableScopes: [resourceGroup().id]
    permissions: [
      {
        actions: [
          'Microsoft.ContainerInstance/containerGroups/read'
          'Microsoft.ContainerInstance/containerGroups/start/action'
          'Microsoft.ContainerInstance/containerGroups/stop/action'
        ]
        notActions: []
      }
    ]
  }
}
resource start 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: group
  name: guid(group.id, starterPrincipalId, 'start-container-group')
  properties: { principalId: starterPrincipalId, principalType: 'ServicePrincipal', roleDefinitionId: startOnly.id }
}
output id string = group.id
