import { describe, expect, it, vi } from 'vitest'
import { mountRoute, settle } from '../__tests__/helpers'
import { HttpApiClient } from '../api/http'
import { fixtureDataset } from '../api/mock/dataset'
import { MockApiClient, demoState } from '../api/mock/MockApiClient'
import { collaborations } from '../api/mock/stats'

describe('SPEC-M9-STATS-COLLAB-UI 年份与合作图请求', () => {
  it('沿用 B 浏览器接口的筛选键及重复键', async () => {
    const fetchImpl = vi.fn(async (_url: RequestInfo | URL) => Response.json({}))
    const api = new HttpApiClient({ fetchImpl })
    await api.getCollaborations({ types: ['paper', 'project'], yearFrom: 2024, yearTo: 2025, fieldIds: ['F01'], institutionIds: ['I02'] })
    const url = new URL(String(fetchImpl.mock.calls[0]![0]), 'http://localhost')
    expect(url.pathname).toBe('/api/v1/b/stats/collaborations')
    expect(url.searchParams.getAll('type')).toEqual(['paper', 'project'])
    expect(url.searchParams.get('year_from')).toBe('2024')
    expect(url.searchParams.get('year_to')).toBe('2025')
    expect(url.searchParams.getAll('field_ids')).toEqual(['F01'])
    expect(url.searchParams.getAll('institution_ids')).toEqual(['I02'])
  })

  it('先筛选再聚合，分母、边权和成果依据都来自同一范围', () => {
    const result = collaborations(fixtureDataset(), { types: ['patent'], yearFrom: 2025, yearTo: 2025, fieldIds: ['F01'], institutionIds: ['I01'] })
    expect(result.denominator).toBe(1)
    expect(result.edges).toEqual([{ a: 'A01', b: 'A02', weight: 1, workIds: ['W02'] }])
  })

  it('统计区块按需加载全量；切换类型和年份后显示正确的分母，清空时撤下旧图', async () => {
    const api = new MockApiClient({ state: demoState(fixtureDataset()) })
    const spy = vi.spyOn(api, 'getCollaborations')
    const { wrapper, router } = await mountRoute('/stats', api)
    const section = () => wrapper.get('section[aria-labelledby="stats-collab"]')
    expect(spy).not.toHaveBeenCalled()
    await section().get('button').trigger('click')
    await settle()
    expect(spy).toHaveBeenCalledTimes(1)
    expect(section().text()).toContain('分母 4 条成果')
    await router.push('/stats?from=2025&to=2025&type=patent')
    await settle()
    expect(spy.mock.lastCall?.[0]).toMatchObject({ types: ['patent'], yearFrom: 2025, yearTo: 2025 })
    expect(section().text()).toContain('分母 1 条成果')
    await router.push('/stats')
    await settle()
    expect(spy).toHaveBeenCalledTimes(2)
    expect(section().find('table').exists()).toBe(false)
    expect(section().get('button').text()).toBe('加载全部合作关系')
  })

  it('保留旧链接两端；指定年份后按范围取图，换端点复用已有结果', async () => {
    const api = new MockApiClient({ state: demoState(fixtureDataset()) })
    const spy = vi.spyOn(api, 'getCollaborations')
    const { wrapper, router } = await mountRoute('/explore/collab?from=A01&to=A02', api)
    expect(spy).toHaveBeenCalledTimes(1)
    await wrapper.get('#collab-year-from').setValue('2025')
    await wrapper.get('#collab-year-to').setValue('2025')
    await wrapper.get('form').trigger('submit')
    await settle()
    expect(router.currentRoute.value.query).toMatchObject({ from: 'A01', to: 'A02', yearFrom: '2025', yearTo: '2025' })
    expect(spy.mock.lastCall?.[0]).toMatchObject({ yearFrom: 2025, yearTo: 2025 })
    expect(wrapper.get('ol a').attributes('href')).toBe('/works/W02')
    await router.push('/explore/collab?from=A02&to=A02&yearFrom=2025&yearTo=2025')
    await settle()
    expect(wrapper.text()).toContain('起点与终点是同一位学者')
    expect(spy).toHaveBeenCalledTimes(2)
  })

  it('倒置年份不发请求，清空年份后只在用户点击时读取全量', async () => {
    const api = new MockApiClient({ state: demoState(fixtureDataset()) })
    const spy = vi.spyOn(api, 'getCollaborations')
    const { wrapper, router } = await mountRoute('/explore/collab?yearFrom=2025&yearTo=2024', api)
    expect(wrapper.get('[role="alert"]').text()).toContain('起始年份不能晚于结束年份')
    expect(spy).not.toHaveBeenCalled()
    await router.push('/explore/collab')
    await settle()
    expect(spy).not.toHaveBeenCalled()
    await wrapper.findAll('button').find(b => b.text() === '加载全部合作关系')!.trigger('click')
    await settle()
    expect(spy).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('1 对合作关系')
  })
})
