<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'
import AppLogo from '@/components/AppLogo.vue'
import UserAvatar from '@/components/UserAvatar.vue'
import { useAuthStore } from '@/stores/auth'
import { useReminderStore } from '@/stores/reminders'
import { useThemeStore } from '@/stores/theme'
import { isNavActive } from '@/utils/nav'
import { CROSS_PORTAL_LINKS } from '@/utils/portal'

const auth = useAuthStore()
const theme = useThemeStore()
const reminders = useReminderStore()
const route = useRoute()
const router = useRouter()
const drawer = ref(false)

// 聊天页底部是输入栏与「发送」按钮，悬浮提醒固定在右下角会压住它（桌面端实测遮挡 31×35）。
// 聊天页把浮窗抬高到输入栏之上，其余页面保持在右下角，功能不隐藏。
const floatBottom = computed(() => (route.path === '/chat' ? 'lg:bottom-24' : 'lg:bottom-7'))

const baseNav = [
  { to: '/', label: '健康首页', icon: 'home' as const },
  { to: '/chat', label: '智能助手', icon: 'chat' as const },
  { to: '/assessment', label: '健康评估', icon: 'pulse' as const },
  { to: '/plans', label: '健康管理', icon: 'calendar' as const },
  { to: '/trends', label: '指标趋势', icon: 'chart' as const },
  { to: '/reports', label: '报告中心', icon: 'list' as const },
  { to: '/reminders', label: '待办提醒', icon: 'bell' as const },
  { to: '/profile', label: '个人中心', icon: 'user' as const },
]

// 管理入口只对库里 role=admin 的账号出现。ensureUser 是挂载后才回来的，
// 所以这里必须是 computed，不能是常量数组。
// 独立门户部署时，管理员去自己的域名/端口进后台，用户端不显示这个入口
const nav = computed(() => [
  ...baseNav,
  ...(auth.isAdmin && CROSS_PORTAL_LINKS ? [{ to: '/admin', label: '管理后台', icon: 'shield' as const }] : []),
])

async function logout() {
  await auth.logout()
  router.push('/login')
}

onMounted(async () => {
  // 会话过期时 ensureUser 会抛，跳登录页的事交给 api 层的过期回调，
  // 这里不接住的话就是一个没人处理的 Promise rejection，它后面的提醒也就拉不到了
  await auth.ensureUser().catch(() => undefined)
  reminders.load().catch(() => undefined)
})
</script>

<template>
  <div class="flex min-h-screen w-full gap-5 p-4 lg:p-6">
    <aside class="glass card-pad-sm hidden w-[236px] shrink-0 flex-col lg:flex lg:sticky lg:top-6 lg:h-[calc(100vh-3rem)] lg:self-start">
      <div class="flex items-center gap-2 px-2 pb-6 pt-2">
        <AppLogo :size="32" />
        <div>
          <p class="text-[14px] font-semibold leading-tight">AlwaysHealthy</p>
          <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">健康评估与管理</p>
        </div>
      </div>

      <nav class="flex flex-1 flex-col gap-1">
        <RouterLink
          v-for="item in nav"
          :key="item.to"
          :to="item.to"
          class="nav-item"
          :class="{ 'is-active': isNavActive(route.path, item.to) }"
        >
          <AppIcon :name="item.icon" />
          <span>{{ item.label }}</span>
          <span
            v-if="item.to === '/reminders' && reminders.unread"
            class="badge-count ml-auto"
          >{{ reminders.unread }}</span>
        </RouterLink>
      </nav>

      <div class="mt-4 flex items-center gap-2 border-t px-2 pt-4" :style="{ borderColor: 'var(--color-border)' }">
        <RouterLink to="/profile" class="flex min-w-0 flex-1 items-center gap-2" aria-label="个人中心头像">
          <UserAvatar :size="32" />
          <span class="min-w-0 truncate text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
            {{ auth.user?.username || '用户' }}
          </span>
        </RouterLink>
        <button class="btn btn-ghost !px-3" @click="theme.toggle()" :aria-label="theme.mode === 'light' ? '切换深色' : '切换浅色'">
          <AppIcon :name="theme.mode === 'light' ? 'moon' : 'sun'" />
        </button>
        <button class="btn btn-ghost ml-auto !px-3" aria-label="退出登录" @click="logout">
          <AppIcon name="logout" />
        </button>
      </div>
    </aside>

    <div class="flex min-w-0 flex-1 flex-col gap-4">
      <!-- 桌面端不再放顶部状态栏，内容直接铺开；小屏只保留一个打开抽屉的入口，否则手机端无法导航 -->
      <header class="glass flex items-center gap-3 px-4 py-2.5 lg:hidden">
        <button class="btn btn-ghost !px-2" aria-label="打开菜单" @click="drawer = true">
          <AppIcon name="menu" />
        </button>
        <span class="text-[13px] font-semibold">AlwaysHealthy</span>
      </header>

      <main class="min-h-0 flex-1">
        <RouterView />
      </main>
    </div>

    <RouterLink
      to="/reminders"
      class="glass-strong fixed right-5 top-5 z-30 flex h-11 items-center justify-center gap-2 shadow-lg transition-[width,padding] lg:right-7 lg:top-auto"
      :class="[floatBottom, reminders.unread ? 'rounded-full px-4' : 'w-11 rounded-full']"
      :aria-label="reminders.unread ? `待办提醒，${reminders.unread} 条未读` : '待办提醒，无未读'"
      data-testid="reminder-float"
    >
      <AppIcon name="bell" :size="19" />
      <span v-if="reminders.unread" class="whitespace-nowrap text-[12px] font-medium">
        待办 <span :style="{ color: 'var(--color-danger)' }">{{ reminders.unread }}</span>
      </span>
    </RouterLink>

    <transition name="fade">
      <div v-if="drawer" class="fixed inset-0 z-40 lg:hidden">
        <div class="absolute inset-0 bg-black/20" @click="drawer = false" />
        <div class="glass-strong card-pad-sm absolute left-3 top-3 bottom-3 w-[250px]">
          <div class="flex items-center justify-between pb-4">
            <span class="text-[13px] font-semibold">导航</span>
            <button class="btn btn-ghost !px-2" aria-label="关闭菜单" @click="drawer = false">
              <AppIcon name="close" />
            </button>
          </div>
          <nav class="flex flex-col gap-1">
            <RouterLink
              v-for="item in nav"
              :key="item.to"
              :to="item.to"
              class="nav-item"
              :class="{ 'is-active': isNavActive(route.path, item.to) }"
              @click="drawer = false"
            >
              <AppIcon :name="item.icon" />
              <span>{{ item.label }}</span>
              <span
                v-if="item.to === '/reminders' && reminders.unread"
                class="badge-count ml-auto"
              >{{ reminders.unread }}</span>
            </RouterLink>
          </nav>
          <button class="btn btn-ghost mt-4 w-full" @click="theme.toggle()">
            {{ theme.mode === 'light' ? '深色主题' : '浅色主题' }}
          </button>
          <button class="btn btn-ghost mt-2 w-full" @click="logout">退出登录</button>
        </div>
      </div>
    </transition>
  </div>
</template>
