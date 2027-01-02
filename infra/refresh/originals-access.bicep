// 原本の置き場(infra/originals)への割り当て。政治資金の原本には、どちらのIDも届かない。
//
// 足すだけの役割は infra/collector が作った物を使う。先にそちらを流しておく。
param accountName string
param builderPrincipalId string
param collectorPrincipalId string

var action = 'Microsoft.Storage/storageAccounts/blobServices/containers/blobs'
var blobDataReader = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '2a2b9908-6ea1-4ae2-8e65-a410df84e7d1')
var collected = '\'houjin-bangou/*\', \'egov-law/*\', \'egov-law-data/*\', \'subsidy-awards/*\''

// 名前が決めた源で始まる物だけに限る条件。操作ごとに1つ書き、AND でつなぐ
func only(operation string, attribute string, allowed string) string =>
  '((!(${operation})) OR (${attribute} ForAnyOfAnyValues:StringLike {${allowed}}))'
var read = 'ActionMatches{\'${action}/read\'} AND NOT SubOperationMatches{\'Blob.List\'}'
var list = 'ActionMatches{\'${action}/read\'} AND SubOperationMatches{\'Blob.List\'}'
var add = 'ActionMatches{\'${action}/add/action\'}'
var path = '@Resource[${action}:path]'
var prefix = '@Request[${action}:prefix]'
var built = '${collected}, \'rs-system/*\''

resource addOnly 'Microsoft.Authorization/roleDefinitions@2022-04-01' existing = {
  name: guid(resourceGroup().id, 'originals-add-only')
}
resource account 'Microsoft.Storage/storageAccounts@2023-05-01' existing = {
  name: accountName
}
resource service 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' existing = {
  parent: account
  name: 'default'
}
resource raw 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' existing = {
  parent: service
  name: 'raw'
}
resource ledger 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' existing = {
  parent: service
  name: 'ledger'
}
resource collectorRaw 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: raw
  name: guid(raw.id, collectorPrincipalId, 'originals-add-only')
  properties: {
    principalId: collectorPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: addOnly.id
    condition: '${only(read, path, collected)} AND ${only(list, prefix, collected)} AND ${only(add, path, collected)}'
    conditionVersion: '2.0'
  }
}
resource collectorLedger 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: ledger
  name: guid(ledger.id, collectorPrincipalId, 'originals-add-only')
  properties: { principalId: collectorPrincipalId, principalType: 'ServicePrincipal', roleDefinitionId: addOnly.id }
}
resource builderRaw 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: raw
  name: guid(raw.id, builderPrincipalId, blobDataReader)
  properties: {
    principalId: builderPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: blobDataReader
    condition: '${only(read, path, built)} AND ${only(list, prefix, built)}'
    conditionVersion: '2.0'
  }
}
resource builderLedger 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: ledger
  name: guid(ledger.id, builderPrincipalId, blobDataReader)
  properties: { principalId: builderPrincipalId, principalType: 'ServicePrincipal', roleDefinitionId: blobDataReader }
}
output blobUrl string = account.properties.primaryEndpoints.blob
