<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AccountPopover from '@/components/AccountPopover.vue'
import AdminTodoFloat from '@/components/AdminTodoFloat.vue'
import AppIcon from '@/components/AppIcon.vue'
import AppLogo from '@/components/AppLogo.vue'
import MarqueeText from '@/components/MarqueeText.vue'
import UserAvatar from '@/components/UserAvatar.vue'
import { useAuthStore } from '@/stores/auth'
import { useThemeStore } from '@/stores/theme'
import { CROSS_PORTAL_LINKS } from '@/utils/portal'

// 管理后台有自己的外壳：侧边栏只有管理菜单，不复用 AppLayout。
// 复用 AppLayout 会让健康首页/智能助手/评估这些用户端入口出现在管理员视野里，
// 而管理员在后台不该看到「待办提醒」和个人健康入口。
const auth = useAuthStore()
const theme = useThemeStore()
const route = useRoute()
const router = useRouter()
const drawer = ref(false)
// 左下角头像点开的账号浮窗。改头像/昵称是低频操作，不值得单开一个菜单页
const accountOpen = ref(false)
// 只有单站部署才谈得上「返回前台」；独立管理员门户没有前台可回
const crossPortalLinks = CROSS_PORTAL_LINKS

const menu = [
  { to: '/admin/overview', label: '管理员总览', icon: 'grid' as const },
  { to: '/admin/accounts', label: '账号', icon: 'user' as const },
  { to: '/admin/knowledge', label: '知识库', icon: 'book' as const },
  { to: '/admin/audit', label: '审计', icon: 'list' as const },
  { to: '/admin/incidents', label: '安全事件', icon: 'shield' as const },
  { to: '/admin/runtime', label: '模型与 Agent', icon: 'pulse' as const },
]

const current = computed(() => route.path)
// 手机端顶栏标题跟当前页面名同步，不再一律写"管理后台"
const currentLabel = computed(() => menu.find((item) => item.to === current.value)?.label || '管理后台')

async function logout() {
  await auth.logout()
  router.push('/login')
}

onMounted(() => {
  void auth.ensureUser().catch(() => undefined)
})
</script>

<template>
  <!-- 外壳锁死一屏，与用户端一致：整页不滚，只有右侧内容区内部滚动 -->
  <div class="shell flex h-screen w-full gap-5 overflow-hidden p-4 lg:p-6">
    <aside class="glass card-pad-sm hidden w-[236px] shrink-0 flex-col lg:flex lg:h-full">
      <div class="flex items-center gap-2 px-2 pb-2 pt-2">
        <AppLogo :size="32" />
        <div>
          <p class="text-[14px] font-semibold leading-tight">AlwaysHealthy</p>
          <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">管理后台</p>
        </div>
      </div>

      <nav class="scroll-thin flex flex-1 flex-col gap-1 overflow-y-auto">
        <RouterLink
          v-for="item in menu"
          :key="item.to"
          :to="item.to"
          class="nav-item"
          :class="{ 'is-active': current === item.to }"
        >
          <AppIcon :name="item.icon" />
          <span>{{ item.label }}</span>
        </RouterLink>
      </nav>

      <!-- 底栏与用户端完全一致：头像+昵称、主题切换、退出登录，三样水平排开。
           管理端的「返回前台」不再占这一格，单站部署时也从底栏移除了 -->
      <div
        class="mt-4 flex items-center gap-2 border-t px-2 pt-4"
        :style="{ borderColor: 'var(--color-border)' }"
      >
        <div class="relative min-w-0 flex-1">
          <button
            class="flex w-full min-w-0 items-center gap-2 rounded-xl text-left"
            type="button"
            aria-label="账号设置"
            :aria-expanded="accountOpen"
            data-testid="account-trigger"
            @click="accountOpen = !accountOpen"
          >
            <UserAvatar :size="32" />
            <MarqueeText
              class="min-w-0 flex-1 text-[12px]"
              :text="auth.displayName || '管理员'"
              :style="{ color: 'var(--color-text-secondary)' }"
            />
          </button>
          <transition name="fade">
            <AccountPopover v-if="accountOpen" @close="accountOpen = false" />
          </transition>
        </div>
        <button
          class="btn btn-ghost !px-3"
          type="button"
          :aria-label="theme.mode === 'light' ? '切换深色' : '切换浅色'"
          @click="theme.toggle()"
        >
          <AppIcon :name="theme.mode === 'light' ? 'moon' : 'sun'" />
        </button>
        <button class="btn btn-ghost ml-auto !px-3" type="button" aria-label="退出登录" @click="logout">
          <AppIcon name="logout" />
        </button>
      </div>
    </aside>

    <div class="flex min-h-0 min-w-0 flex-1 flex-col gap-4">
      <!-- 桌面端隐藏顶栏：管理后台字样与页面标题重复，侧栏已表明身份；仅手机端保留，
           且标题跟随当前页面，不再固定写"管理后台" -->
      <header class="glass flex shrink-0 items-center justify-between px-4 py-3 lg:hidden">
        <div class="flex items-center gap-3">
          <button class="btn btn-ghost !px-2" aria-label="打开菜单" @click="drawer = true">
            <AppIcon name="menu" />
          </button>
          <div>
            <p class="text-[13px] font-medium">{{ currentLabel }}</p>
          </div>
        </div>
        <RouterLink v-if="crossPortalLinks" to="/" class="chip">前台首页</RouterLink>
      </header>

      <!-- 管理端唯一可滚动区域。各面板内容再长也只在这里滚 -->
      <main class="scroll-thin min-h-0 flex-1 overflow-y-auto">
        <RouterView />
      </main>
    </div>

    <transition name="fade">
      <div v-if="drawer" class="fixed inset-0 z-40 lg:hidden">
        <div class="absolute inset-0 bg-black/20" @click="drawer = false" />
        <div class="glass-strong card-pad-sm absolute bottom-3 left-3 top-3 flex w-[250px] flex-col">
          <div class="flex items-center justify-between pb-4">
            <span class="text-[13px] font-semibold">管理菜单</span>
            <button class="btn btn-ghost !px-2" type="button" aria-label="关闭菜单" @click="drawer = false">
              <AppIcon name="close" />
            </button>
          </div>
          <nav class="flex flex-col gap-1">
            <RouterLink
              v-for="item in menu"
              :key="item.to"
              :to="item.to"
              class="nav-item"
              :class="{ 'is-active': current === item.to }"
              @click="drawer = false"
            >
              <AppIcon :name="item.icon" />
              <span>{{ item.label }}</span>
            </RouterLink>
          </nav>
          <RouterLink v-if="crossPortalLinks" to="/" class="btn btn-ghost mt-4 w-full" @click="drawer = false">返回前台</RouterLink>
          <!-- 手机端没有左下角头像区，账号入口放在这里，仍以浮窗形式改头像与昵称 -->
          <div class="relative mt-2">
            <button
              class="btn btn-ghost flex w-full items-center gap-2"
              type="button"
              aria-label="账号设置"
              @click="accountOpen = !accountOpen"
            >
              <UserAvatar :size="22" />
              <span class="min-w-0 flex-1 truncate text-left text-[12px]">{{ auth.displayName || '管理员' }}</span>
            </button>
            <transition name="fade">
              <AccountPopover v-if="accountOpen" @close="accountOpen = false" />
            </transition>
          </div>
          <button class="btn btn-ghost mt-2 w-full" type="button" @click="theme.toggle()">
            {{ theme.mode === 'light' ? '深色主题' : '浅色主题' }}
          </button>
          <button class="btn btn-ghost mt-2 w-full" type="button" @click="logout">退出登录</button>
        </div>
      </div>
    </transition>

    <!-- 待办浮窗挂在壳上，不挂在 AdminView：切菜单不该重新挂载，否则位置会闪一下 -->
    <AdminTodoFloat />
  </div>
</template>
