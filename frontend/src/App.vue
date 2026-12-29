<script setup lang="ts">
const preview = import.meta.env.VITE_READ_ONLY === 'true'
// 外壳：导航、会话入口与模拟模式提示。管理入口只是显示上的引导，权限以服务端为准。
import { computed, onMounted, ref } from 'vue'
import { RouterLink, RouterView, useRouter } from 'vue-router'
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
  <a class="visually-hidden" href="#main">跳到主要内容</a>
  <header class="site-header">
    <div class="page row header-row">
      <RouterLink to="/" class="brand">学术成果分享平台</RouterLink>
      <nav aria-label="主导航" class="row">
        <RouterLink to="/works">成果</RouterLink>
        <RouterLink to="/scholars">学者</RouterLink>
        <RouterLink to="/stats">统计</RouterLink>
        <RouterLink v-for="f in features" :key="f.id" :to="f.path">
          {{ f.navLabel }}<span v-if="f.status === 'candidate'" class="small muted">（候选）</span>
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
        <RouterLink v-else :to="{ path: '/login', query: { redirect: router.currentRoute.value.fullPath } }">登录</RouterLink>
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
  <main id="main">
    <RouterView />
  </main>
</template>

<style scoped>
.site-header {
  border-bottom: 1px solid #274b56;
  background: #173b47;
  color: #f3f7f8;
}

.header-row {
  justify-content: space-between;
  gap: 12px 20px;
  min-height: 68px;
  padding-top: var(--space-2);
  padding-bottom: var(--space-2);
}

.brand {
  font-weight: 700;
  text-decoration: none;
  color: #ffffff;
  white-space: nowrap;
  font-size: 1.05rem;
}

.header-row nav {
  gap: 4px;
}

.header-row nav a {
  display: inline-flex;
  align-items: center;
  min-height: 40px;
  padding: 7px 10px;
  border-radius: 5px;
  color: #e0eaed;
  text-decoration: none;
  white-space: nowrap;
}

.header-row nav a:hover {
  color: #fff;
  background: #254e59;
}

.header-row nav a[aria-current='page'],
.header-row nav a.router-link-active {
  font-weight: 700;
  color: #fff;
  background: #2a5a61;
  box-shadow: inset 0 -2px #e2ad55;
}

.header-row nav .muted {
  color: #c2d2d5;
}

.user-area {
  gap: 8px;
  color: #e0eaed;
}

.user-area a {
  color: #fff;
}

.user-area button {
  min-height: 36px;
  border-color: #91aaaf;
  color: #fff;
  background: #244d57;
}

.user-area button:hover {
  background: #315e66;
}

.mock-banner {
  margin: 0;
  padding: 9px var(--space-3);
  text-align: center;
  font-size: 0.875rem;
  background: var(--color-simulated-bg);
  color: var(--color-simulated-text);
  border-bottom: 1px solid #ddd5ef;
}

@media (max-width: 900px) {
  .header-row {
    align-items: center;
  }

  .header-row nav {
    order: 3;
    width: 100%;
    flex-wrap: nowrap;
    overflow-x: auto;
    padding: 2px 0 4px;
    scrollbar-width: thin;
  }

  .header-row nav a {
    flex: 0 0 auto;
  }

  .user-area {
    margin-left: auto;
  }
}

@media (max-width: 520px) {
  .header-row {
    gap: 4px 10px;
  }

  .brand {
    font-size: 0.98rem;
  }

  .user-area {
    gap: 6px;
  }

  .user-area .small {
    display: none;
  }

  .mock-banner {
    text-align: left;
  }
}
</style>
