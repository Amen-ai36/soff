<script setup lang="ts">
// 首页：检索为主，领域为第二入口。依据真实问卷 Q4（n=30）：从关键词进入 15 人，从领域分类进入 9 人。
import { onMounted, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import LoadStateView from '../components/LoadStateView.vue'
import { useApi } from '../composables/useApi'
import { useAsync } from '../composables/useAsync'
import { MESSAGES, MAX_KEYWORD_LENGTH } from '../domain/searchQuery'
import { WORK_TYPES, type Facets, type WorkType } from '../domain/types'
import { TYPE_LABEL } from '../domain/display'
import atlas from '../assets/atlas-orbits.svg?no-inline'

const typeCopy: Record<WorkType, { code: string; title: string; shape: string }> = {
  paper: { code: '01', title: '浏览期刊论文与会议成果', shape: 'M5 4h9l5 5v11H5zm9 0v5h5M8 12h8m-8 4h8' },
  patent: { code: '02', title: '查找技术发明与专利记录', shape: 'M9 17h6m-5 4h4M8 12a5 5 0 1 1 8 0c-1 1-2 2-2 4h-4c0-2-1-3-2-4z' },
  project: { code: '03', title: '探索科研项目与研究主题', shape: 'M5 5h14v14H5zm0 4h14M9 13h2m2 0h2m-6 3h6' },
  award: { code: '04', title: '浏览获奖成果与表彰记录', shape: 'M8 4h8v4a4 4 0 1 1-8 0zm0 2H5v2a3 3 0 0 0 3 3m8-5h3v2a3 3 0 0 1-3 3m-4 1v6m-4 2h8' },
}

const api = useApi()
const router = useRouter()
const target = ref<'works' | 'scholars'>('works')
const keyword = ref('')
const error = ref('')
const { state: facetState, showSpinner: facetSpinner, run: runFacets } = useAsync<Facets>()

function loadFacets(): void {
  void runFacets((signal) => api.getFacets({ signal }))
}

onMounted(loadFacets)

function submit(): void {
  const q = keyword.value.trim()
  if (q.length > MAX_KEYWORD_LENGTH) {
    error.value = MESSAGES.keywordTooLong
    return
  }
  error.value = ''
  if (target.value === 'works') void router.push({ path: '/works', query: q === '' ? {} : { q } })
  else void router.push({ path: '/scholars', query: q === '' ? {} : { name: q } })
}
</script>

<template>
  <div class="page home-page">
    <section class="atlas-hero" aria-labelledby="home-title">
      <div class="atlas-hero-content">
        <p class="eyebrow hero-eyebrow"><span aria-hidden="true"></span> 开放学术目录</p>
        <h1 id="home-title">发现学术成果，<br />沿线索继续探索<span>。</span></h1>
        <p class="hero-description">从一篇论文、一位学者开始，查找成果来源，了解研究方向与合作关系。</p>
        <form role="search" class="hero-search" @submit.prevent="submit">
          <fieldset class="row search-target">
            <legend class="visually-hidden">检索对象</legend>
            <label><input v-model="target" type="radio" value="works" /> <span>成果</span></label>
            <label><input v-model="target" type="radio" value="scholars" /> <span>学者</span></label>
          </fieldset>
          <div class="search-line">
            <label for="home-q" class="visually-hidden">关键词</label>
            <svg class="search-glass" viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="10.8" cy="10.8" r="5.4" stroke="currentColor" stroke-width="1.7"/><path d="m15 15 4.2 4.2" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>
            <input
              id="home-q"
              v-model="keyword"
              type="search"
              :placeholder="target === 'works' ? '输入主题词或成果题名' : '输入学者姓名'"
              :aria-invalid="error ? 'true' : undefined"
              aria-describedby="home-q-hint home-q-error"
            />
            <button type="submit" class="primary">检索 <span aria-hidden="true">→</span></button>
          </div>
          <p id="home-q-error" class="field-error" aria-live="polite">{{ error }}</p>
          <p id="home-q-hint" class="small">成果检索匹配题名、关键词和摘要；也可直接<RouterLink to="/works">浏览全部成果</RouterLink>。</p>
        </form>
      </div>
      <img class="atlas-illustration" :src="atlas" alt="" width="540" height="480" fetchpriority="high" />
    </section>

    <section class="home-section" aria-labelledby="home-types">
      <div class="home-section-title">
        <div><p class="eyebrow">成果分类</p><h2 id="home-types">从你关心的类型出发</h2></div>
        <RouterLink class="text-link" to="/works">查看全部成果 <span aria-hidden="true">↗</span></RouterLink>
      </div>
      <ul class="type-grid" role="list">
        <li v-for="type in WORK_TYPES" :key="type">
          <RouterLink class="type-tile" :class="'type-' + type" :to="{ path: '/works', query: { type } }">
            <span class="type-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" width="22" height="22"><path :d="typeCopy[type].shape" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round" /></svg></span>
            <span class="type-index" aria-hidden="true">{{ typeCopy[type].code }} <span>↗</span></span>
            <strong>{{ TYPE_LABEL[type] }}</strong>
            <span class="small muted">{{ typeCopy[type].title }}</span>
          </RouterLink>
        </li>
      </ul>
    </section>

    <section class="home-section field-directory" aria-labelledby="home-fields">
      <p class="eyebrow">研究方向</p>
      <h2 id="home-fields">按研究领域浏览</h2>
      <LoadStateView :state="facetState" :show-spinner="facetSpinner" @retry="loadFacets">
        <ul v-if="facetState.data?.fields.length" class="row field-links" role="list">
          <li v-for="field in facetState.data.fields" :key="field.id">
            <RouterLink class="chip" :to="{ path: '/works', query: { field: field.id } }">{{ field.name ?? field.id }}</RouterLink>
          </li>
        </ul>
        <p v-if="facetState.data && facetState.data.fields.length === 0" class="muted">暂无领域分类。</p>
      </LoadStateView>
    </section>
  </div>
</template>
