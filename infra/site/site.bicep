param siteName string
param location string

resource site 'Microsoft.Web/staticSites@2024-04-01' = {
  name: siteName
  location: location
  sku: {
    name: 'Free'
    tier: 'Free'
  }
  properties: {
    // GitHubとは連携させない。組み立て済みの中身を、CIから渡す。
    allowConfigFileUpdates: true
    stagingEnvironmentPolicy: 'Disabled'
  }
}

output defaultHostname string = site.properties.defaultHostname
