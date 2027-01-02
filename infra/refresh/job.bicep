// 週1回の取得のジョブ、見張りが読む権限、失敗のメール。形は infra/collector/job.bicep と同じ。
param location string
param jobName string
param environmentId string
param image string
param registryServer string
param collectorId string
param collectorClientId string
param originalsUrl string
param buildsUrl string
param builderId string
param watcherPrincipalId string
param mailActionGroupId string
param cronExpression string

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
      // 取得のほかに、版ができるのを最長110分待つ
      replicaTimeout: 10800
      // やり直さない。続きは次の回がする
      replicaRetryLimit: 0
      registries: [{ server: registryServer, identity: collectorId }]
    }
    template: {
      containers: [
        {
          name: 'collect'
          image: image
          // イメージは政治資金のジョブと同じ。動かす物だけを変える
          command: ['/app/.venv/bin/python', '-m', 'jgkg.collect_public_sources']
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            { name: 'AZURE_CLIENT_ID', value: collectorClientId }
            { name: 'ORIGINALS_ACCOUNT_URL', value: originalsUrl }
            { name: 'BUILDS_ACCOUNT_URL', value: buildsUrl }
            { name: 'BUILDER_ID', value: builderId }
          ]
        }
      ]
    }
  }
}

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
  properties: { principalId: watcherPrincipalId, principalType: 'ServicePrincipal', roleDefinitionId: readRuns.id }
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
    actions: [{ actionGroupId: mailActionGroupId }]
  }
}
output jobId string = job.id
