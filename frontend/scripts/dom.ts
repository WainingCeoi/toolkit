import { GlobalRegistrator } from '@happy-dom/global-registrator'

function offline(): never {
  throw new Error('Unexpected network request in a frontend test')
}

GlobalRegistrator.register({
  url: 'http://localhost/',
  settings: { fetch: { interceptor: { beforeAsyncRequest: offline, beforeSyncRequest: offline } } },
})
