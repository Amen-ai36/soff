// B 组浏览器 API 适配层。历史接口假设见架构文档 02 第 8 节；答辩联调见 SPEC-M9-FINAL-INTEGRATION。

import { randomRequestKey } from '../domain/requestKey'
import { isErrorKind, kindFromStatus } from '../domain/errors'
import type {
  ClaimApplication,
  ClaimDecision,
  ClaimStatus,
  ClaimSubmission,
  CollabFilter,
  Collaborations,
  CollectionTask,
  Facets,
  FieldDistribution,
  Hotspots,
  InstitutionRanking,
  MaintainView,
  Page,
  ProfileUpdate,
  ScholarPortal,
  ScholarQuery,
  ScholarSummary,
  Session,
  SourceOption,
  StatsFilter,
  TaskCreate,
  TypeDistribution,
  VisibilityResult,
  VisibilityUpdate,
  WorkDetail,
  WorkQuery,
  WorkSummary,
} from '../domain/types'
import { ApiError, abortError } from './errors'
import { keysToCamel, keysToSnake, toCamel } from './naming'
import type { ApiClient, RequestOptions } from './port'

const B_API_BASE = `${import.meta.env.BASE_URL}api/v1/b`

export const DEFAULT_TIMEOUT_MS = 10_000
const COLLABORATION_TIMEOUT_MS = 40_000

type QueryValue = string | number | null | undefined | readonly (string | number)[]

export interface HttpOptions {
  baseUrl?: string
  timeoutMs?: number
  fetchImpl?: typeof fetch
  /** 自定义部署或测试可提供 CSRF 头；默认 B 组接口从会话获取令牌。 */
  csrfHeaders?: () => Record<string, string>
}

/** A-03：多值参数用重复键；空值不发送。 */
export function buildQuery(params: Record<string, QueryValue>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined) continue
    if (Array.isArray(value)) {
      for (const v of value) search.append(key, String(v))
    } else if (value !== '') {
      search.append(key, String(value))
    }
  }
  const text = search.toString()
  return text === '' ? '' : `?${text}`
}

export function workQueryParams(q: WorkQuery): Record<string, QueryValue> {
  return {
    q: q.q,
    type: q.types,
    year_from: q.yearFrom,
    year_to: q.yearTo,
    field_ids: q.fieldIds,
    institution_ids: q.institutionIds,
    sort: q.sort,
    page: q.page,
    page_size: q.pageSize,
  }
}

function statsParams(f: Partial<StatsFilter>): Record<string, QueryValue> {
  return { type: f.types, year_from: f.yearFrom, year_to: f.yearTo }
}

function readMetaCsrf(): Record<string, string> {
  if (typeof document === 'undefined') return {}
  const token = document.querySelector('meta[name="csrf-token"]')?.getAttribute('content')
  return token ? { 'X-CSRF-Token': token } : {}
}

async function readJson(response: Response): Promise<unknown> {
  const text = await response.text()
  if (text === '') return null
  try {
    return JSON.parse(text) as unknown
  } catch {
    return null
  }
}

/** A-05、A-06：错误体为 {code, message, trace_id, field_errors}；code 不可识别时按状态码归类。 */
async function toApiError(response: Response): Promise<ApiError> {
  const body = await readJson(response)
  const record = body !== null && typeof body === 'object' ? (body as Record<string, unknown>) : {}
  const kind = isErrorKind(record.code) ? record.code : kindFromStatus(response.status)
  const traceId =
    (typeof record.trace_id === 'string' ? record.trace_id : null) ?? response.headers.get('x-trace-id')
  const fieldErrors: Record<string, string> = {}
  if (record.field_errors !== null && typeof record.field_errors === 'object') {
    for (const [k, v] of Object.entries(record.field_errors as Record<string, unknown>)) {
      if (typeof v === 'string') fieldErrors[toCamel(k)] = v
      if (v && typeof v === 'object' && 'field' in v && 'message' in v &&
          typeof v.field === 'string' && typeof v.message === 'string') {
        fieldErrors[toCamel(v.field)] = v.message
      }
    }
  }
  return new ApiError(kind, { traceId, fieldErrors })
}

export class HttpApiClient implements ApiClient {
  readonly mode = 'http' as const
  private readonly baseUrl: string
  private readonly timeoutMs: number
  private readonly collaborationTimeoutMs: number
  private readonly fetchImpl: typeof fetch
  private readonly csrfHeaders: () => Record<string, string>
  private readonly useSessionCsrf: boolean
  private csrfToken: string | null = null
  private sessionPending: Promise<Session | null> | null = null

  constructor(options: HttpOptions = {}) {
    this.baseUrl = (options.baseUrl ?? B_API_BASE).replace(/\/$/, '')
    this.timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS
    this.collaborationTimeoutMs = options.timeoutMs ?? COLLABORATION_TIMEOUT_MS
    this.fetchImpl = options.fetchImpl ?? ((input, init) => globalThis.fetch(input, init))
    this.csrfHeaders = options.csrfHeaders ?? readMetaCsrf
    this.useSessionCsrf = options.csrfHeaders === undefined && this.baseUrl === B_API_BASE
  }

  async request<T>(method: string, path: string, body?: unknown, options: RequestOptions = {}): Promise<T> {
    const controller = new AbortController()
    const outer = options.signal
    if (outer?.aborted) throw abortError()
    const forwardAbort = () => controller.abort()
    outer?.addEventListener('abort', forwardAbort)
    let timedOut = false
    const timer = setTimeout(() => {
      timedOut = true
      controller.abort()
    }, method === 'GET' && path.split('?')[0] === '/stats/collaborations'
      ? this.collaborationTimeoutMs : this.timeoutMs)

    try {
      const headers: Record<string, string> = { Accept: 'application/json' }
      if (method !== 'GET') {
        if (this.useSessionCsrf && this.csrfToken === null) await this.getSession()
        Object.assign(headers, this.csrfHeaders())
        if (this.csrfToken) headers['X-CSRF-Token'] = this.csrfToken
      }
      const multipart = body instanceof FormData
      if (body !== undefined && !multipart) headers['Content-Type'] = 'application/json'
      let response: Response
      try {
        response = await this.fetchImpl(`${this.baseUrl}${path}`, {
          method,
          headers,
          // 不把令牌放进 URL 或 localStorage；同源凭据由浏览器管理。
          credentials: 'same-origin',
          body: multipart ? body : body === undefined ? undefined : JSON.stringify(keysToSnake(body)),
          signal: controller.signal,
        })
      } catch {
        if (timedOut) throw new ApiError('TIMEOUT')
        if (outer?.aborted) throw abortError()
        throw new ApiError('NETWORK')
      }
      if (!response.ok) {
        if (response.status === 401) this.csrfToken = null
        throw await toApiError(response)
      }
      if (response.status === 204) return undefined as T
      const payload = await readJson(response)
      if (payload === null || typeof payload !== 'object') {
        throw new ApiError('DEPENDENCY_UNAVAILABLE', { traceId: response.headers.get('x-trace-id') })
      }
      const result = keysToCamel<T>(payload)
      if (this.useSessionCsrf && path === '/session' && result && typeof result === 'object' &&
          'csrfToken' in result && typeof result.csrfToken === 'string') {
        this.csrfToken = result.csrfToken
      }
      return result
    } finally {
      clearTimeout(timer)
      outer?.removeEventListener('abort', forwardAbort)
    }
  }

  private get<T>(path: string, options?: RequestOptions): Promise<T> {
    return this.request<T>('GET', path, undefined, options)
  }

  private enc(id: string): string {
    return encodeURIComponent(id)
  }

  async getSession(options?: RequestOptions): Promise<Session | null> {
    const load = async () => {
      try {
        const result = await this.get<Session | { userId: null }>('/session', options)
        return !result || result.userId === null ? null : result
      } catch (error) {
        if (error instanceof ApiError && error.kind === 'UNAUTHENTICATED') return null
        throw error
      }
    }
    if (options?.signal) return load()
    this.sessionPending ??= load().finally(() => { this.sessionPending = null })
    return this.sessionPending
  }

  login(username: string, password: string): Promise<Session> {
    return this.request<Session>('POST', '/session', { username, password })
  }

  async logout(): Promise<void> {
    await this.request<void>('DELETE', '/session')
    this.csrfToken = null
  }

  getCatalogStatus(): Promise<{ simulationCount: number; realCount: number }> {
    return this.get('/catalog-status')
  }

  getFacets(options?: RequestOptions): Promise<Facets> {
    return this.get('/facets', options)
  }

  searchWorks(query: WorkQuery, options?: RequestOptions): Promise<Page<WorkSummary>> {
    return this.searchPage('/works', workQueryParams(query), query.page, options)
  }

  getWork(id: string, options?: RequestOptions): Promise<WorkDetail> {
    return this.get(`/works/${this.enc(id)}`, options)
  }

  searchScholars(query: ScholarQuery, options?: RequestOptions): Promise<Page<ScholarSummary>> {
    return this.searchPage('/scholars', {
      name: query.name,
      field_ids: query.fieldIds,
      institution_ids: query.institutionIds,
      page: query.page,
      page_size: query.pageSize,
    }, query.page, options)
  }

  // A refreshed or shared search URL has no cached context yet.
  private async searchPage<T>(path: string, params: Record<string, QueryValue>, page: number, options?: RequestOptions): Promise<Page<T>> {
    let context = options?.queryContext
    if (this.baseUrl === B_API_BASE && page > 1 && !context) {
      const first = await this.get<Page<T>>(`${path}${buildQuery({ ...params, page: 1 })}`, options)
      context = first.queryContext
      if (!context) throw new ApiError('DEPENDENCY_UNAVAILABLE')
    }
    return this.get(`${path}${buildQuery({ ...params, query_context: context })}`, options)
  }

  getPortal(scholarId: string, options?: RequestOptions): Promise<ScholarPortal> {
    return this.get(`/scholars/${this.enc(scholarId)}/portal`, options)
  }

  evidenceDownloadUrl(evidenceId: string): string {
    return this.baseUrl.replace(/\/b$/, '') + `/private/evidence/${this.enc(evidenceId)}/content`
  }

  async uploadEvidence(file: File, requestKey: string): Promise<string> {
    const body = new FormData()
    body.set('file', file)
    body.set('request_key', requestKey)
    const result = await this.request<{ evidenceId: string; valid: boolean }>('POST', '/private/evidence', body)
    if (!result.valid) throw new ApiError('INVALID_INPUT')
    return result.evidenceId
  }

  submitClaim(submission: ClaimSubmission): Promise<ClaimApplication> {
    return this.request('POST', '/claims', submission)
  }

  listMyClaims(options?: RequestOptions): Promise<ClaimApplication[]> {
    return this.get('/me/claims', options)
  }

  getMaintainView(scholarId: string, options?: RequestOptions): Promise<MaintainView> {
    return this.get(`/scholars/${this.enc(scholarId)}/maintain`, options)
  }

  updateProfile(scholarId: string, update: ProfileUpdate): Promise<MaintainView> {
    return this.request('PATCH', `/scholars/${this.enc(scholarId)}/profile`, { ...update, requestKey: randomRequestKey() })
  }

  setVisibility(scholarId: string, update: VisibilityUpdate): Promise<VisibilityResult> {
    return this.request('PUT', `/scholars/${this.enc(scholarId)}/visibility`, { ...update, requestKey: randomRequestKey() })
  }

  getTypeDistribution(filter: StatsFilter, options?: RequestOptions): Promise<TypeDistribution> {
    return this.get(`/stats/types${buildQuery(statsParams(filter))}`, options)
  }

  getInstitutionRanking(filter: StatsFilter, options?: RequestOptions): Promise<InstitutionRanking> {
    return this.get(`/stats/institutions${buildQuery(statsParams(filter))}`, options)
  }

  getFieldDistribution(filter: StatsFilter, options?: RequestOptions): Promise<FieldDistribution> {
    return this.get(`/stats/fields${buildQuery(statsParams(filter))}`, options)
  }

  getHotspots(filter: StatsFilter, options?: RequestOptions): Promise<Hotspots> {
    return this.get(`/stats/hotspots${buildQuery(statsParams(filter))}`, options)
  }

  getCollaborations(filter: CollabFilter, options?: RequestOptions): Promise<Collaborations> {
    const params = { ...statsParams(filter), field_ids: filter.fieldIds, institution_ids: filter.institutionIds }
    return this.get(`/stats/collaborations${buildQuery(params)}`, options)
  }

  listClaimsForReview(status: ClaimStatus | null, options?: RequestOptions): Promise<ClaimApplication[]> {
    return this.get(`/admin/claims${buildQuery({ status })}`, options)
  }

  decideClaim(applicationId: string, decision: ClaimDecision): Promise<ClaimApplication> {
    return this.request('POST', `/admin/claims/${this.enc(applicationId)}/decision`, decision)
  }

  listTasks(options?: RequestOptions): Promise<CollectionTask[]> {
    return this.get('/admin/tasks', options)
  }

  listSources(options?: RequestOptions): Promise<SourceOption[]> {
    return this.get('/admin/sources', options)
  }

  createTask(create: TaskCreate): Promise<CollectionTask> {
    return this.request('POST', '/admin/tasks', create)
  }

  stopTask(taskId: string, expectedVersion: number): Promise<CollectionTask> {
    return this.request('POST', `/admin/tasks/${this.enc(taskId)}/stop`, { expectedVersion, requestKey: randomRequestKey() })
  }

  retryTask(taskId: string, expectedVersion: number): Promise<CollectionTask> {
    return this.request('POST', `/admin/tasks/${this.enc(taskId)}/retry`, { expectedVersion, requestKey: randomRequestKey() })
  }
}
