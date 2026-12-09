<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'
import AppLogo from '@/components/AppLogo.vue'
import MarqueeText from '@/components/MarqueeText.vue'
import ReminderFloat from '@/components/ReminderFloat.vue'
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

// 聊天页自己就是「左会话栏 + 右消息区」两段，消息区内部已独立滚动。
// 外壳的 main 若再套一层滚动，会出现两条滚动条，且输入栏会被推着一起滚。
// 这类页面让 main 不滚，由页面自己填满可用高度。
const mainScrolls = computed(() => route.path !== '/chat')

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
  <!-- 外壳锁死一屏：整页不再随窗口滚动，只有右侧内容区自己滚。
       左右两栏都是圆角矩形面板，间距 16，颜色靠描边分层不靠底色 -->
  <div class="shell flex h-screen w-full gap-4 overflow-hidden p-4 lg:p-5">
    <aside class="glass card-pad-sm hidden w-[240px] shrink-0 flex-col lg:flex lg:h-full">
      <div class="flex items-center gap-2 px-2 pb-5 pt-2">
        <AppLogo :size="32" />
        <div>
          <p class="text-[14px] font-semibold leading-tight">AlwaysHealthy</p>
          <p class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">健康评估与管理</p>
        </div>
      </div>

      <nav class="scroll-thin flex flex-1 flex-col gap-1 overflow-y-auto">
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
          <MarqueeText
            class="min-w-0 flex-1 text-[12px]"
            :text="auth.displayName || '用户'"
            :style="{ color: 'var(--color-text-secondary)' }"
          />
        </RouterLink>
        <button class="btn btn-ghost !px-3" @click="theme.toggle()" :aria-label="theme.mode === 'light' ? '切换深色' : '切换浅色'">
          <AppIcon :name="theme.mode === 'light' ? 'moon' : 'sun'" />
        </button>
        <button class="btn btn-ghost ml-auto !px-3" aria-label="退出登录" @click="logout">
          <AppIcon name="logout" />
        </button>
      </div>
    </aside>

    <!-- 右栏：与左栏同规格的圆角矩形，但材质保持原样——不加底色与阴影，
         只留一圈描边把它框出来。内容在框内自己滚，
         移动端 header 留在框内作为第一条。
         聊天页内部本来就是「会话栏 + 消息区」两张圆角卡，外层再描一圈就成了双层边框，
         所以那一页把框去掉，让三张卡平级 -->
    <div
      class="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden"
      :class="mainScrolls ? 'shell-panel' : ''"
    >
      <header class="flex shrink-0 items-center gap-3 px-4 py-3 lg:hidden" :style="{ borderBottom: '1px solid var(--color-panel-border)' }">
        <button class="btn btn-ghost !px-2" aria-label="打开菜单" @click="drawer = true">
          <AppIcon name="menu" />
        </button>
        <span class="text-[13px] font-semibold">AlwaysHealthy</span>
      </header>

      <!-- 唯一可滚动的区域。页面内容再长也只在这里滚，不会把整页顶出去；
           聊天页例外：它自己分栏且消息区独立滚动，这里不再套一层。
           右栏成了有边框的面板，内容需要自己的内距，否则卡片贴边 -->
      <main
        class="min-h-0 flex-1"
        :class="mainScrolls ? 'scroll-thin overflow-y-auto p-4 lg:p-5' : 'overflow-hidden'"
      >
        <RouterView />
      </main>
    </div>

    <ReminderFloat :unread="reminders.unread" />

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
