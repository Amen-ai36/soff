<script setup lang="ts">
const preview = import.meta.env.VITE_READ_ONLY === 'true'
// 外壳：导航、会话入口与模拟模式提示。管理入口只是显示上的引导，权限以服务端为准。
import { computed, onMounted, ref } from 'vue'
import { RouterLink, RouterView, useRouter } from 'vue-router'
import mark from './assets/atlas-mark.svg?no-inline'
import { useApi } from './composables/useApi'
import { useSession } from './composables/useSession'
import { useFeatures } from './features/registry'

const api = useApi()
const session = useSession()
const features = useFeatures()
const router = useRouter()

const user = computed(() => session.state.session)
const catalog = ref<{ simulationCount: number; realCount: number } | null>(null)
onMounted(async () => {
  if (!api.getCatalogStatus) return
  try {
    catalog.value = await api.getCatalogStatus()
  } catch {
    // Data pages display their own request errors.
  }
})

async function logout(): Promise<void> {
  try {
    await session.logout()
  } finally {
    void router.push('/')
  }
}
</script>

<template>
  <a class="visually-hidden skip-link" href="#main">跳到主要内容</a>
  <header class="site-header">
    <div class="page row header-row">
      <RouterLink to="/" class="brand" aria-label="学术成果分享平台首页">
        <img class="brand-mark" :src="mark" alt="" width="42" height="42" />
        <span><strong>学术成果分享平台</strong><small aria-hidden="true">RESEARCH ATLAS</small></span>
      </RouterLink>
      <nav aria-label="主导航" class="row primary-nav">
        <RouterLink to="/works">成果</RouterLink>
        <RouterLink to="/scholars">学者</RouterLink>
        <RouterLink to="/stats">统计</RouterLink>
        <RouterLink v-for="f in features" :key="f.id" :to="f.path">
          {{ f.navLabel }}<span v-if="f.status === 'candidate'" class="nav-suffix"> · 候选</span>
        </RouterLink>
        <template v-if="session.isAdmin.value">
          <RouterLink to="/admin/review">认领审核</RouterLink>
          <RouterLink to="/admin/tasks">采集任务</RouterLink>
        </template>
      </nav>
      <div v-if="!preview" class="row user-area">
        <template v-if="user">
          <RouterLink to="/me/claims">我的认领</RouterLink>
          <span class="small">{{ user.displayName }}</span>
          <button type="button" @click="logout">退出</button>
        </template>
        <RouterLink v-else class="sign-in" :to="{ path: '/login', query: { redirect: router.currentRoute.value.fullPath } }">登录</RouterLink>
      </div>
    </div>
  </header>
  <p v-if="api.mode === 'mock'" class="mock-banner" role="note">
    模拟模式：页面数据全部为合成数据，不是真实学术记录，也未连接后端服务。
  </p>
  <p v-else-if="catalog && catalog.simulationCount > 0" class="mock-banner" role="note">
    当前数据版本含 {{ catalog.simulationCount }} 条模拟成果、{{ catalog.realCount }} 条真实成果。
  </p>
  <p v-else-if="preview" class="mock-banner" role="note">
    B 组 · 只读联调 · {{ catalog ? catalog.realCount + ' 条真实成果' : '等待后端目录' }}
  </p>
  <main id="main" tabindex="-1">
    <RouterView />
  </main>
  <footer class="site-footer">
    <div class="page row footer-row">
      <span>学术成果分享平台</span>
      <span class="small muted">成果检索 · 学者门户 · 统计分析</span>
    </div>
  </footer>
</template>
