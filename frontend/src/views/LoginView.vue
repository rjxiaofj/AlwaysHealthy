<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { ApiError } from '@/api/client'
import { authApi } from '@/api'
import AppLogo from '@/components/AppLogo.vue'
import type { AccountRole } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { PORTAL } from '@/utils/portal'
import { safeRedirect } from '@/utils/redirect'

const auth = useAuthStore()
const router = useRouter()
const route = useRoute()

type Mode = 'login' | 'register'

const tabs: { value: AccountRole; label: string }[] = [
  { value: 'user', label: '用户登录' },
  { value: 'admin', label: '管理员登录' },
]

// 独立管理员门户只保留管理员通道；单站与用户门户默认停在用户登录
const tab = ref<AccountRole>(PORTAL === 'admin' ? 'admin' : 'user')
// 只有同站部署才需要切换身份的两个选项卡；独立门户各自只有一个身份，不显示选项卡
const showRoleTabs = PORTAL === 'auto'
const mode = ref<Mode>('login')
const username = ref('')
const password = ref('')
const confirmPassword = ref('')
const captchaId = ref('')
const captchaAnswer = ref('')
const captchaSvg = ref('')
const captchaBusy = ref(false)
const adminCode = ref('')
const error = ref('')

const isAdminTab = computed(() => tab.value === 'admin')
const heading = computed(() => {
  if (mode.value === 'register') return isAdminTab.value ? '注册管理员账号' : '注册新账号'
  return isAdminTab.value ? '管理员登录' : '登录'
})
const subheading = computed(() => {
  if (mode.value === 'register') {
    return isAdminTab.value ? '需要管理员邀请码，注册后进入管理后台' : '新账号会自动创建一份健康档案'
  }
  return isAdminTab.value ? '管理部门账号，查看服务状态与安全事件' : '使用账号继续你的健康档案'
})
const submitLabel = computed(() => {
  if (auth.pending) return '处理中'
  if (mode.value === 'register') return isAdminTab.value ? '注册管理员并进入后台' : '注册并进入'
  return isAdminTab.value ? '进入管理后台' : '登录'
})
const switchLabel = computed(() => {
  if (mode.value === 'register') return '已有账号，去登录'
  return isAdminTab.value ? '没有管理员账号？管理员注册' : '没有账号，去注册'
})

const captchaImage = computed(() =>
  captchaSvg.value ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(captchaSvg.value)}` : '',
)

async function loadCaptcha(showError = true) {
  captchaBusy.value = true
  captchaAnswer.value = ''
  try {
    const challenge = await authApi.captcha()
    captchaId.value = challenge.captcha_id
    captchaSvg.value = challenge.svg
  } catch (exc) {
    captchaId.value = ''
    captchaSvg.value = ''
    if (showError) error.value = exc instanceof ApiError ? exc.message : '验证码加载失败，请稍后重试'
  } finally {
    captchaBusy.value = false
  }
}

function switchTab(next: AccountRole) {
  if (tab.value === next) return
  tab.value = next
  // 换身份就回到登录态，别把上一个身份的注册表单和错误提示带过去；
  // 用户名保留，方便同名账号在两个通道之间试
  mode.value = 'login'
  error.value = ''
  password.value = ''
  confirmPassword.value = ''
  captchaAnswer.value = ''
  adminCode.value = ''
}

function toggleMode() {
  mode.value = mode.value === 'login' ? 'register' : 'login'
  error.value = ''
  adminCode.value = ''
  confirmPassword.value = ''
  captchaAnswer.value = ''
  if (mode.value === 'register') void loadCaptcha()
}

async function submit() {
  error.value = ''
  if (username.value.length < 3 || password.value.length < 8) {
    error.value = '用户名至少 3 位，密码至少 8 位'
    return
  }
  if (mode.value === 'register' && password.value !== confirmPassword.value) {
    error.value = '两次输入的密码不一致'
    return
  }
  if (mode.value === 'register' && (!captchaId.value || !captchaAnswer.value.trim())) {
    error.value = '请填写图形验证码'
    return
  }
  if (mode.value === 'register' && isAdminTab.value && !adminCode.value.trim()) {
    error.value = '请填写管理员邀请码'
    return
  }
  try {
    if (mode.value === 'login') {
      await auth.login(username.value, password.value, tab.value)
    } else {
      await auth.register(
        username.value,
        password.value,
        tab.value,
        isAdminTab.value ? adminCode.value.trim() : undefined,
        {
          confirmPassword: confirmPassword.value,
          captchaId: captchaId.value,
          captchaAnswer: captchaAnswer.value.trim(),
        },
      )
    }
    // 按选中的通道决定去向：管理员从「用户登录」进来仍是看前台，
    // 侧边栏的管理入口由 /users/me 的 role 决定，两件事分开。
    // 独立管理员门户没有前台，落点固定回后台。
    if (PORTAL === 'admin') {
      router.push('/admin')
    } else {
      router.push(tab.value === 'admin' ? '/admin' : safeRedirect(route.query.redirect))
    }
  } catch (exc) {
    error.value = exc instanceof ApiError ? exc.message : '网络异常，请稍后重试'
    if (mode.value === 'register') await loadCaptcha(false)
  }
}
</script>

<template>
  <div class="login-shell flex items-center justify-center p-6">
    <div class="grid w-full max-w-[960px] gap-6 lg:grid-cols-[1.1fr_0.9fr]">
      <!-- 左侧只保留品牌与主标题。副标题与免责说明已按需求删除，
           登录页不承担解释系统的职责。内容少了一半后改为垂直居中，
           否则 justify-between 会把品牌和标题一起顶到最上面，和右侧卡片对不齐 -->
      <section class="hidden flex-col justify-center p-4 lg:flex">
        <div>
          <div class="mb-8 flex items-center gap-3">
            <AppLogo :size="36" />
            <span class="text-[15px] font-semibold">AlwaysHealthy</span>
          </div>
          <h1 class="text-[32px] font-semibold leading-tight">
            把健康评估<br />变成可以执行的日常
          </h1>
        </div>
      </section>

      <section
        class="glass-strong flex h-[664px] max-h-[calc(100dvh-3rem)] flex-col overflow-y-auto p-6 lg:p-8"
        data-testid="login-card"
      >
        <div v-if="showRoleTabs" class="segment" role="tablist" aria-label="登录身份">
          <button
            v-for="item in tabs"
            :key="item.value"
            class="segment-item"
            :class="{ 'is-active': tab === item.value }"
            type="button"
            role="tab"
            :aria-selected="tab === item.value"
            @click="switchTab(item.value)"
          >
            {{ item.label }}
          </button>
        </div>

        <h2 class="mt-6 min-h-[26px] text-[18px] font-semibold">{{ heading }}</h2>
        <p class="mt-1 min-h-[36px] text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">{{ subheading }}</p>

        <form class="mt-6 flex flex-1 flex-col gap-4" @submit.prevent="submit">
          <div>
            <label class="label" for="username">用户名</label>
            <input id="username" v-model="username" class="field" autocomplete="username" placeholder="字母数字下划线" />
          </div>
          <div>
            <label class="label" for="password">密码</label>
            <input
              id="password"
              v-model="password"
              class="field"
              type="password"
              :autocomplete="mode === 'login' ? 'current-password' : 'new-password'"
              placeholder="至少 8 位"
            />
          </div>
          <div v-if="mode === 'register'">
            <label class="label" for="confirm-password">再次确认密码</label>
            <input
              id="confirm-password"
              v-model="confirmPassword"
              class="field"
              type="password"
              autocomplete="new-password"
              placeholder="再输入一次密码"
            />
          </div>
          <div v-if="mode === 'register'">
            <label class="label" for="captcha-answer">图形验证码</label>
            <div class="grid grid-cols-[minmax(0,1fr)_132px] gap-2">
              <input
                id="captcha-answer"
                v-model="captchaAnswer"
                class="field"
                inputmode="numeric"
                autocomplete="off"
                placeholder="输入计算结果"
              />
              <button
                class="flex h-[42px] items-center justify-center overflow-hidden rounded-[12px] border disabled:opacity-60"
                :style="{ borderColor: 'var(--color-border)', background: 'var(--color-bg-secondary)' }"
                type="button"
                :disabled="captchaBusy"
                aria-label="刷新图形验证码"
                title="看不清？点击换一题"
                @click="loadCaptcha()"
              >
                <img v-if="captchaImage" :src="captchaImage" alt="算术验证码，点击换一题" class="h-full w-full object-cover" />
                <span v-else class="text-[11px]">{{ captchaBusy ? '加载中' : '点击加载' }}</span>
              </button>
            </div>
          </div>
          <div v-if="mode === 'register' && isAdminTab">
            <label class="label" for="admin-code">管理员邀请码</label>
            <input
              id="admin-code"
              v-model="adminCode"
              class="field"
              type="password"
              autocomplete="off"
              placeholder="由部署方配置"
            />
            <p class="mt-1.5 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              邀请码由部署方配置，未配置时不开放管理员注册。
            </p>
          </div>
          <!-- 错误行常驻占位：出现/清空时不改变卡片高度，也不把提交按钮往下顶 -->
          <p
            class="min-h-[18px] text-[12px]"
            :style="{ color: 'var(--color-danger)' }"
            role="alert"
            data-testid="login-error"
          >
            {{ error }}
          </p>
          <button class="btn btn-primary mt-auto w-full" type="submit" :disabled="auth.pending" data-testid="login-submit">
            {{ submitLabel }}
          </button>
        </form>

        <button
          class="mt-4 w-full text-center text-[12px]"
          :style="{ color: 'var(--color-text-secondary)' }"
          type="button"
          @click="toggleMode"
        >
          {{ switchLabel }}
        </button>
      </section>
    </div>
  </div>
</template>

<style scoped>
/* 登录页同样锁一屏，不做整页滚动。手机上高度按真实可视区算，
   地址栏收起时不至于把登录按钮顶出屏幕 */
.login-shell {
  min-height: 100vh;
  min-height: 100dvh;
}
</style>
