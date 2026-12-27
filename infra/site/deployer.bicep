// CIがサイトを配るときのID。鍵もパスワードも持たない。
//
// GitHubが発行する短命のトークンを、主体(subject)が一致したときだけ信頼する。
// できることは、このサイトの配信用トークンを読むことだけである。
param siteName string
param location string
param identityName string

@description('信頼するワークフローの主体。`repo:<所有者>@<番号>/<リポジトリ>@<番号>:ref:refs/heads/main` の形')
param githubSubject string

resource site 'Microsoft.Web/staticSites@2024-04-01' existing = {
  name: siteName
}

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: identityName
  location: location
}

resource trust 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2023-01-31' = {
  parent: identity
  name: 'github-main'
  properties: {
    issuer: 'https://token.actions.githubusercontent.com'
    subject: githubSubject
    audiences: ['api://AzureADTokenExchange']
  }
}

// 既製の役割では、サイトの設定や独自ドメインまで変えられてしまう
resource role 'Microsoft.Authorization/roleDefinitions@2022-04-01' = {
  name: guid(resourceGroup().id, 'site-deployer')
  properties: {
    roleName: 'Static site deployer (${uniqueString(resourceGroup().id)})'
    description: '静的サイトの配信用トークンを読むことだけができる'
    type: 'CustomRole'
    permissions: [
      {
        actions: ['Microsoft.Web/staticSites/listsecrets/action']
        notActions: []
      }
    ]
    assignableScopes: [resourceGroup().id]
  }
}

resource assignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(site.id, identity.id, role.id)
  scope: site
  properties: {
    roleDefinitionId: role.id
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

output clientId string = identity.properties.clientId
