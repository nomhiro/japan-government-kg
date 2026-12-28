// 週1回の取得のジョブ、見張りが読む権限、失敗のメール。
param location string
param jobName string
param environmentId string
param image string
param registryServer string
param collectorId string
param collectorClientId string
param originalsAccount string
param watcherPrincipalId string
param cronExpression string
param watchRunsUrl string

var once = { parallelism: 1, replicaCompletionCount: 1 }

resource job 'Microsoft.App/jobs@2025-01-01' = {
  name: jobName
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${collectorId}': {} }
  }
  properties: {
    environmentId: environmentId
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: empty(cronExpression) ? 'Manual' : 'Schedule'
      manualTriggerConfig: empty(cronExpression) ? once : null
      scheduleTriggerConfig: empty(cronExpression) ? null : union(once, { cronExpression: cronExpression })
      // 定期公表の回は約4時間かかる(2024年分の実績)
      replicaTimeout: 28800
      // やり直さない。続きは次の回が取る
      replicaRetryLimit: 0
      registries: [{ server: registryServer, identity: collectorId }]
    }
    template: {
      containers: [
        {
          name: 'collect'
          image: image
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            { name: 'AZURE_CLIENT_ID', value: collectorClientId }
            { name: 'ORIGINALS_ACCOUNT', value: originalsAccount }
            { name: 'WATCH_RUNS_URL', value: watchRunsUrl }
          ]
        }
      ]
    }
  }
}

// 見張りは、実行の履歴だけを読める。起動はできない。履歴の応答には、イメージの名前と
// 環境変数の値(置き場の名前)が入るので、公開の場に応答を出さない
resource readRuns 'Microsoft.Authorization/roleDefinitions@2022-04-01' = {
  name: guid(resourceGroup().id, 'read-job-executions')
  properties: {
    roleName: 'Job execution reader (${uniqueString(resourceGroup().id)})'
    description: 'ジョブの実行の履歴を読むことだけができる'
    type: 'CustomRole'
    assignableScopes: [resourceGroup().id]
    permissions: [{ actions: ['Microsoft.App/jobs/executions/read'], notActions: [] }]
  }
}
resource watch 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: job
  name: guid(job.id, watcherPrincipalId, 'read-job-executions')
  properties: {
    principalId: watcherPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: readRuns.id
  }
}

var owner = '8e3af657-a8ff-443c-a75c-2fe8c4bcb635'

resource mail 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: '${jobName}-mail'
  location: 'global'
  properties: {
    enabled: true
    groupShortName: 'collector'
    // 宛先はサブスクリプションの所有者。住所をここに書かない
    armRoleReceivers: [{ name: 'owner', roleId: owner, useCommonAlertSchema: true }]
  }
}
resource failed 'Microsoft.Insights/metricAlerts@2018-03-01' = {
  name: '${jobName}-failed'
  location: 'global'
  properties: {
    severity: 2
    enabled: true
    scopes: [job.id]
    evaluationFrequency: 'PT1H'
    windowSize: 'P1D'
    autoMitigate: true
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          criterionType: 'StaticThresholdCriterion'
          name: 'failed'
          metricNamespace: 'Microsoft.App/jobs'
          metricName: 'Executions'
          dimensions: [{ name: 'state', operator: 'Include', values: ['Failed'] }]
          operator: 'GreaterThan'
          threshold: 0
          timeAggregation: 'Total'
        }
      ]
    }
    actions: [{ actionGroupId: mail.id }]
  }
}
output jobId string = job.id
