<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { consentApi, profileApi, reportApi, wearableApi } from '@/api'
import { apiUrl, tokens } from '@/api/client'
import type {
  ConsentRecord,
  EmergencyEvent,
  ExtractedDocument,
  FileItem,
  Profile,
  ReportSummary,
  WearableStatus,
} from '@/api/types'
import AccountSettings from '@/components/AccountSettings.vue'
import AppIcon from '@/components/AppIcon.vue'
import { useToastStore } from '@/stores/toast'
import { downloadBlob } from '@/utils/download'
import { ageSource, buildProfilePatch, formFromProfile } from '@/views/profileLogic'

const toast = useToastStore()
const route = useRoute()
const router = useRouter()
const profile = ref<Profile | null>(null)
const reports = ref<ReportSummary[]>([])
const files = ref<FileItem[]>([])
const consents = ref<ConsentRecord[]>([])
const emergencies = ref<EmergencyEvent[]>([])
const wearable = ref<WearableStatus | null>(null)
const wearableBusy = ref('')
const busy = ref(false)
const uploading = ref(false)
const downloading = ref('')
const deletingFile = ref('')
const reparsingFile = ref('')
const deletingHistory = ref('')
const extracted = ref<ExtractedDocument | null>(null)
const extracting = ref('')
const selectedCodes = ref<string[]>([])
const selectedProfileKeys = ref<string[]>([])
const applying = ref(false)
const ageInfo = computed(() => (profile.value ? ageSource(profile.value) : { text: '', hint: '' }))

const wearableLabels: Record<string, string> = {
  connected: '已绑定',
  unbound: '未绑定',
  reauth_required: '需重新授权',
  error: '同步异常',
}

const wearableLabel = computed(() => {
  if (!wearable.value) return '读取失败'
  if (!wearable.value.configured) return '未配置'
  return wearableLabels[wearable.value.status] || wearable.value.status
})

const wearableTone = computed(() => {
  if (!wearable.value?.configured) return 'chip-muted'
  if (wearable.value.bound) return 'chip-active'
  if (wearable.value.status === 'reauth_required' || wearable.value.status === 'error') return 'chip-muted'
  return 'chip-muted'
})

// 绑定流程可视化：三步，按当前状态高亮「进行到哪一步」。
// done 已完成的步、active 当前应做的步、todo 还没到的步
const huaweiSteps = computed(() => {
  const w = wearable.value
  const configured = !!w?.configured
  const bound = !!w?.bound
  const synced = !!(w?.last_sync_at && !w?.last_error)
  return [
    { key: 'config', title: '配置华为凭据', desc: '部署侧填写 Client ID 与密钥', state: configured ? 'done' : 'active' },
    { key: 'auth', title: '授权绑定手表', desc: '跳转华为账号页授权步数读取', state: bound ? 'done' : configured ? 'active' : 'todo' },
    { key: 'sync', title: '同步步数', desc: '拉取近 7 天步数进入趋势图', state: synced ? 'done' : bound ? 'active' : 'todo' },
  ] as const
})

const consentOptions = [
  { type: 'health_data', label: '健康数据处理', desc: '保存并使用健康档案与指标记录生成评估' },
  { type: 'ai_analysis', label: 'AI 辅助分析', desc: '把必要的健康描述发送给模型生成建议，不发送账号与令牌' },
]

const form = ref({
  birth_date: '',
  sex: '',
  height_cm: '',
  weight_kg: '',
  waist_cm: '',
  occupation: '',
  sleep_hours: '',
  exercise_days: '',
  sedentary_hours: '',
  smoking_status: '',
  drinking_frequency: '',
})

const history = ref({ history_type: 'personal', condition_code: 'hypertension', description: '' })

const conditions = [
  { code: 'hypertension', label: '高血压' },
  { code: 'diabetes', label: '糖尿病' },
  { code: 'dyslipidemia', label: '血脂异常' },
  { code: 'chd', label: '冠心病' },
  { code: 'stroke', label: '脑卒中' },
  { code: 'cvd', label: '心血管疾病' },
]

async function load() {
  try {
    const [data, reportList, fileList, consentList, emergencyList, wearableStatus] = await Promise.all([
      profileApi.get(),
      reportApi.list(),
      profileApi.files(),
      consentApi.list(),
      // 急救事件是附加信息，读不到不该把整个档案页拖成空白
      profileApi.emergencyEvents().catch(() => []),
      // 华为状态读失败只影响这张卡，不挡其它内容
      wearableApi.status().catch(() => null),
    ])
    profile.value = data
    reports.value = reportList
    files.value = fileList
    consents.value = consentList
    emergencies.value = emergencyList
    wearable.value = wearableStatus
    form.value = formFromProfile(data)
  } catch (error) {
    // 不接住的话首屏只剩几个空状态，看着像「我什么都没填」，其实是没读出来
    toast.error(error instanceof Error ? error.message : '读取档案失败')
  }
}

async function save() {
  busy.value = true
  try {
    profile.value = await profileApi.patch(buildProfilePatch(form.value))
    toast.success('档案已更新')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '保存失败')
  } finally {
    busy.value = false
  }
}

async function addHistory() {
  try {
    await profileApi.addHistory({
      history_type: history.value.history_type,
      condition_code: history.value.condition_code,
      description: history.value.description || undefined,
    })
    history.value.description = ''
    toast.success('已记录')
    await load()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '记录失败')
  }
}

async function upload(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  uploading.value = true
  try {
    const result = await profileApi.upload(file)
    const hint =
      result.parse_status === 'parsed'
        ? '文件已上传并完成识别'
        : result.parse_status === 'unsupported'
          ? '文件已保存，这份资料没有可读取的文字层'
          : '文件已保存，解析失败'
    toast.success(hint)
    files.value = await profileApi.files()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '上传失败')
  } finally {
    uploading.value = false
    input.value = ''
  }
}

async function openExtracted(item: FileItem) {
  if (extracted.value?.id === item.id) {
    extracted.value = null
    selectedCodes.value = []
    selectedProfileKeys.value = []
    return
  }
  extracting.value = item.id
  try {
    const detail = await profileApi.extracted(item.id)
    extracted.value = detail
    selectedCodes.value = detail.fields.map((field) => field.metric_code)
    selectedProfileKeys.value = detail.profile_fields.map((field) => field.field_key)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '读取识别结果失败')
  } finally {
    extracting.value = ''
  }
}

function toggleCode(code: string) {
  const index = selectedCodes.value.indexOf(code)
  if (index >= 0) selectedCodes.value.splice(index, 1)
  else selectedCodes.value.push(code)
}

function toggleProfileKey(key: string) {
  const index = selectedProfileKeys.value.indexOf(key)
  if (index >= 0) selectedProfileKeys.value.splice(index, 1)
  else selectedProfileKeys.value.push(key)
}

async function applyExtracted() {
  if (!extracted.value) return
  if (selectedCodes.value.length === 0 && selectedProfileKeys.value.length === 0) return
  applying.value = true
  try {
    const result = await profileApi.applyExtracted(extracted.value.id, selectedCodes.value, selectedProfileKeys.value)
    const parts: string[] = []
    if (result.applied > 0) parts.push(`写入 ${result.applied} 项指标`)
    if (result.profile_applied > 0) parts.push(`更新 ${result.profile_applied} 项档案字段`)
    toast.success(parts.length ? `已${parts.join('、')}` : '这些内容已经写入过，未重复记录')
    extracted.value = null
    selectedCodes.value = []
    selectedProfileKeys.value = []
    await load()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '写入失败')
  } finally {
    applying.value = false
  }
}

function sizeText(size: number) {
  return size > 1024 * 1024 ? `${(size / 1024 / 1024).toFixed(1)} MB` : `${Math.round(size / 1024)} KB`
}

const PARSE_LABELS: Record<string, string> = {
  parsed: '已识别',
  unsupported: '无法识别',
  failed: '解析失败',
  pending: '待解析',
}

function parseText(status: string) {
  return PARSE_LABELS[status] ?? status
}

async function downloadFile(item: FileItem) {
  downloading.value = item.id
  try {
    // 下载接口要鉴权，不能直接用 a 标签跳转
    const response = await fetch(apiUrl(`/files/${item.id}/download`), {
      headers: { Authorization: `Bearer ${tokens.access}` },
    })
    if (!response.ok) throw new Error('下载失败')
    const blob = await response.blob()
    downloadBlob(blob, item.original_filename)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '下载失败')
  } finally {
    downloading.value = ''
  }
}

async function removeFile(item: FileItem) {
  if (!window.confirm(`删除「${item.original_filename}」？已写入指标表的数值不会一起删除。`)) return
  deletingFile.value = item.id
  try {
    await profileApi.deleteFile(item.id)
    toast.success('资料已删除')
    files.value = await profileApi.files()
    if (extracted.value?.id === item.id) extracted.value = null
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '删除失败')
  } finally {
    deletingFile.value = ''
  }
}

async function reparseFile(item: FileItem) {
  if (!window.confirm('重新识别会覆盖这份资料的识别结果，已写入的指标不会改变。继续？')) return
  reparsingFile.value = item.id
  try {
    const result = await profileApi.reparseFile(item.id)
    const hint =
      result.parse_status === 'parsed'
        ? '重新识别完成'
        : result.parse_status === 'unsupported'
          ? '重新识别后仍没有可读取的文字'
          : '重新识别失败'
    toast.success(hint)
    files.value = await profileApi.files()
    if (extracted.value?.id === item.id) extracted.value = null
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '重新识别失败')
  } finally {
    reparsingFile.value = ''
  }
}

async function removeHistory(item: { id: string; condition_code: string }) {
  if (!window.confirm('删除这条既往史记录？')) return
  deletingHistory.value = item.id
  try {
    await profileApi.deleteHistory(item.id)
    toast.success('记录已删除')
    await load()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '删除失败')
  } finally {
    deletingHistory.value = ''
  }
}

async function setConsent(type: string, granted: boolean) {
  try {
    await consentApi.set(type, granted)
    consents.value = await consentApi.list()
    toast.success(granted ? '已授权' : '已撤回授权')
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '操作失败')
  }
}

function consentStatus(type: string) {
  const latest = consents.value.find((item) => item.consent_type === type)
  return latest ? latest.consent_status : 'none'
}

function consentStatusText(status: string) {
  if (status === 'granted') return '已授权'
  if (status === 'revoked') return '已撤回'
  return status
}

function wearableTime(value: string | null) {
  return value ? new Date(value).toLocaleString('zh-CN') : '尚未同步'
}

async function connectWearable() {
  if (!wearable.value?.configured) {
    toast.error('当前部署未配置华为凭据，请先在部署环境填写 HUAWEI_CLIENT_ID 与 HUAWEI_CLIENT_SECRET')
    return
  }
  wearableBusy.value = 'authorize'
  try {
    const data = await wearableApi.authorize()
    // 授权在华为自己的页面完成，回跳由后端回调接收
    window.location.assign(data.url)
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '发起授权失败')
  } finally {
    wearableBusy.value = ''
  }
}

async function refreshWearable() {
  wearable.value = await wearableApi.status().catch(() => null)
}

async function syncWearable() {
  wearableBusy.value = 'sync'
  try {
    const result = await wearableApi.sync()
    toast.success(`步数同步完成：新增 ${result.written} 天，更新 ${result.updated} 天`)
    await refreshWearable()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '同步失败')
    await refreshWearable()
  } finally {
    wearableBusy.value = ''
  }
}

async function unbindWearable() {
  if (!window.confirm('解除绑定后不再读取华为步数，已同步的记录保留。继续？')) return
  wearableBusy.value = 'unbind'
  try {
    await wearableApi.unbind()
    toast.success('已解除华为手表绑定')
    await refreshWearable()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '解绑失败')
  } finally {
    wearableBusy.value = ''
  }
}

async function applyWearableCallback() {
  const result = route.query.wearable
  if (typeof result !== 'string') return
  if (result === 'connected') {
    toast.success('华为手表已绑定，可以同步步数了')
  } else if (result === 'error') {
    const message = typeof route.query.message === 'string' ? route.query.message : '华为绑定失败'
    toast.error(message)
  }
  // 回调参数只用来提示一次，留在地址栏会让刷新重复弹
  await router.replace({ path: '/profile' })
}

onMounted(async () => {
  await load()
  await applyWearableCallback()
})
</script>

<template>
  <div class="flex flex-col gap-4">
    <section class="glass card-pad">
      <div class="page-head">
        <div class="min-w-0">
          <h1 class="page-title">个人中心</h1>
          <p class="page-subtitle">
            档案版本 v{{ profile?.profile_version ?? '-' }}，任何字段修改都会递增版本，历史评估保留当时的快照
          </p>
        </div>
        <div class="flex items-center gap-2">
          <span v-if="profile?.bmi" class="chip">BMI {{ profile.bmi }}</span>
          <span v-if="profile?.age" class="chip">{{ profile.age }} 岁</span>
        </div>
      </div>
    </section>

    <div class="grid items-stretch gap-4 xl:grid-cols-2">
      <section class="glass card-pad">
        <div class="card-head">
          <h2 class="card-title">头像与昵称</h2>
        </div>
        <div class="flex-1">
          <AccountSettings />
        </div>
      </section>

      <section class="glass card-pad flex flex-col">
        <div class="card-head">
          <h2 class="card-title">华为手表</h2>
          <span class="chip" :class="wearableTone">{{ wearableLabel }}</span>
        </div>
        <template v-if="wearable">
          <p class="text-[12px] leading-relaxed" :style="{ color: 'var(--color-text-secondary)' }">
            通过华为 Health Kit 读取你授权的基础步数。心率、睡眠属于高阶数据，需要企业资质，当前不读取也不展示。
          </p>

          <!-- 可视化三步流程：图标+连线显示进度，比一段状态文字直观 -->
          <ol class="mt-4 flex items-stretch">
            <li
              v-for="(step, index) in huaweiSteps"
              :key="step.key"
              class="huawei-step flex flex-1 flex-col items-center text-center"
              :class="`is-${step.state}`"
              :data-state="step.state"
            >
              <div class="flex w-full items-center">
                <span class="huawei-line" :class="{ 'is-hidden': index === 0 }" />
                <span class="huawei-dot">
                  <AppIcon v-if="step.state === 'done'" name="check" :size="14" />
                  <span v-else class="text-[11px] font-semibold">{{ index + 1 }}</span>
                </span>
                <span class="huawei-line" :class="{ 'is-hidden': index === huaweiSteps.length - 1 }" />
              </div>
              <p class="mt-2 text-[12px] font-medium">{{ step.title }}</p>
              <p class="mt-0.5 px-1 text-[10.5px] leading-snug" :style="{ color: 'var(--color-text-tertiary)' }">
                {{ step.desc }}
              </p>
            </li>
          </ol>

          <p v-if="!wearable.configured" class="mt-3 text-[11px] leading-relaxed" :style="{ color: 'var(--color-text-tertiary)' }">
            当前部署未配置华为凭据。在 deployment/.env 填写 HUAWEI_CLIENT_ID、HUAWEI_CLIENT_SECRET 和回调地址后重建后端，这里才会出现绑定入口。
          </p>
          <p v-else-if="wearable.bound" class="mt-3 text-[11px] leading-relaxed" :style="{ color: 'var(--color-text-tertiary)' }">
            最近同步 {{ wearableTime(wearable.last_sync_at) }} · 授权到期
            {{ wearableTime(wearable.access_expires_at) }}
          </p>
          <p v-else class="mt-3 text-[11px] leading-relaxed" :style="{ color: 'var(--color-text-tertiary)' }">
            尚未绑定。点绑定后会跳到华为账号授权页，授权完成回到这里同步步数。
          </p>
          <p v-if="wearable.last_error" class="mt-2 text-[11px]" :style="{ color: 'var(--color-danger)' }">
            {{ wearable.last_error }}
          </p>
          <p class="mt-2 text-[11px] leading-relaxed" :style="{ color: 'var(--color-text-tertiary)' }">
            设备读数先记为待核验，只进趋势图，不进入评估快照。
          </p>
          <div class="mt-auto flex flex-wrap gap-2 pt-3">
            <button
              v-if="wearable.configured && !wearable.bound"
              class="btn btn-primary"
              type="button"
              :disabled="wearableBusy === 'authorize'"
              @click="connectWearable"
            >
              {{ wearableBusy === 'authorize' ? '正在跳转' : '绑定华为手表' }}
            </button>
            <button
              v-if="wearable.bound && wearable.configured"
              class="btn btn-primary"
              type="button"
              :disabled="wearableBusy === 'sync'"
              @click="syncWearable"
            >
              {{ wearableBusy === 'sync' ? '同步中' : '同步步数' }}
            </button>
            <button
              v-if="wearable.bound"
              class="btn btn-ghost"
              type="button"
              :disabled="wearableBusy === 'unbind'"
              @click="unbindWearable"
            >
              {{ wearableBusy === 'unbind' ? '解绑中' : '解除绑定' }}
            </button>
          </div>
        </template>
        <p v-else class="text-[12px]" :style="{ color: 'var(--color-text-tertiary)' }">
          读取华为绑定状态失败，可刷新页面重试。
        </p>
      </section>
    </div>

    <div class="grid gap-4 xl:grid-cols-2">
      <section class="glass card-pad xl:row-span-2">
        <h2 class="card-title">基础信息</h2>
        <div class="grid gap-3 sm:grid-cols-2">
          <div>
            <label class="label" for="birth">出生日期</label>
            <input id="birth" v-model="form.birth_date" class="field" type="date" />
            <p v-if="profile" class="mt-1 text-[11px] leading-relaxed" :style="{ color: 'var(--color-text-tertiary)' }">
              <template v-if="ageInfo.text">{{ ageInfo.text }} · </template>{{ ageInfo.hint }}
            </p>
          </div>
          <div>
            <label class="label" for="sex">性别</label>
            <select id="sex" v-model="form.sex" class="field">
              <option value="">未填写</option>
              <option value="male">男</option>
              <option value="female">女</option>
            </select>
          </div>
          <div>
            <label class="label" for="height">身高 cm</label>
            <input id="height" v-model="form.height_cm" class="field" inputmode="decimal" />
          </div>
          <div>
            <label class="label" for="weight">体重 kg</label>
            <input id="weight" v-model="form.weight_kg" class="field" inputmode="decimal" />
          </div>
          <div>
            <label class="label" for="waist">腰围 cm</label>
            <input id="waist" v-model="form.waist_cm" class="field" inputmode="decimal" />
          </div>
          <div>
            <label class="label" for="job">职业</label>
            <input id="job" v-model="form.occupation" class="field" />
          </div>
        </div>

        <h2 class="card-title mt-5">生活方式</h2>
        <div class="grid gap-3 sm:grid-cols-2">
          <div>
            <label class="label" for="sleep">平均睡眠时长 h</label>
            <input id="sleep" v-model="form.sleep_hours" class="field" inputmode="decimal" />
          </div>
          <div>
            <label class="label" for="exercise">每周运动天数</label>
            <input id="exercise" v-model="form.exercise_days" class="field" inputmode="numeric" />
          </div>
          <div>
            <label class="label" for="sedentary">每日久坐时长 h</label>
            <input id="sedentary" v-model="form.sedentary_hours" class="field" inputmode="decimal" />
          </div>
          <div>
            <label class="label" for="smoke">吸烟情况</label>
            <select id="smoke" v-model="form.smoking_status" class="field">
              <option value="">未填写</option>
              <option value="never">从不</option>
              <option value="former">已戒</option>
              <option value="current">当前吸烟</option>
            </select>
          </div>
          <div>
            <label class="label" for="drink">饮酒频率</label>
            <select id="drink" v-model="form.drinking_frequency" class="field">
              <option value="">未填写</option>
              <option value="never">不饮酒</option>
              <option value="occasional">偶尔</option>
              <option value="daily">每日</option>
            </select>
          </div>
        </div>

        <button class="btn btn-primary mt-4 self-start" :disabled="busy" @click="save">{{ busy ? '保存中' : '保存档案' }}</button>
      </section>

      <section class="glass card-pad">
        <h2 class="card-title">既往史与家族史</h2>
          <div class="grid gap-2 sm:grid-cols-[110px_1fr]">
            <select v-model="history.history_type" class="field">
              <option value="personal">本人</option>
              <option value="family">家族</option>
            </select>
            <select v-model="history.condition_code" class="field">
              <option v-for="item in conditions" :key="item.code" :value="item.code">{{ item.label }}</option>
            </select>
          </div>
          <input v-model="history.description" class="field mt-2" placeholder="补充说明，可留空" />
          <button class="btn btn-ghost mt-2" @click="addHistory">添加记录</button>

          <ul class="mt-3 flex flex-col gap-1">
            <li v-for="item in profile?.medical_histories || []" :key="item.id" class="flex items-center justify-between gap-2 text-[12px]">
              <span>
                {{ item.history_type === 'family' ? '家族' : item.history_type === 'allergy' ? '过敏' : '本人' }} ·
                {{ conditions.find((c) => c.code === item.condition_code)?.label || item.condition_code }}
                <span v-if="item.description" :style="{ color: 'var(--color-text-tertiary)' }"> · {{ item.description }}</span>
              </span>
              <button
                class="btn btn-ghost !px-2 !py-1 text-[11px]"
                :disabled="deletingHistory === item.id"
                @click="removeHistory(item)"
              >
                {{ deletingHistory === item.id ? '删除中' : '删除' }}
              </button>
            </li>
          </ul>
        </section>

        <section class="glass card-pad">
          <div class="card-head">
            <h2 class="card-title">历史报告</h2>
            <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">共 {{ reports.length }} 份</span>
          </div>
          <ul class="mt-2 flex flex-col gap-1">
            <li v-for="item in reports" :key="item.id">
              <RouterLink :to="`/reports/${item.id}`" class="flex items-center justify-between gap-2 text-[12px]">
                <span class="flex min-w-0 items-center gap-2">
                  <span class="chip shrink-0">{{ item.report_type === 'tracking' ? '周期报告' : '评估报告' }}</span>
                  <span class="truncate">{{ item.title }}</span>
                </span>
                <span class="shrink-0" :style="{ color: 'var(--color-text-tertiary)' }">{{ new Date(item.created_at).toLocaleDateString('zh-CN') }}</span>
              </RouterLink>
            </li>
          </ul>
          <p v-if="!reports.length" class="mt-2 text-[12px]" :style="{ color: 'var(--color-text-tertiary)' }">暂无报告</p>
        </section>
    </div>

    <div class="grid items-stretch gap-4 xl:grid-cols-2">
      <section class="glass card-pad flex flex-col">
        <h2 class="card-title">体检资料</h2>
        <input
          class="field"
          type="file"
          accept=".pdf,.docx,.xlsx,.jpg,.jpeg,.png,.webp"
          :disabled="uploading"
          @change="upload"
        />
        <p class="mt-2 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
          支持 PDF、Word(docx)、Excel(xlsx)、JPG、PNG、WEBP，单个不超过 10MB。文本类直接读取文字，图片与扫描件走多模态识别。
          识别结果需要你逐项勾选确认后，才会写入指标记录或更新档案。
        </p>
        <ul class="mt-2 flex flex-col gap-2">
          <li v-for="item in files" :key="item.id" class="flex flex-col gap-1">
            <div class="flex items-center justify-between gap-2 text-[12px]">
              <span class="truncate">{{ item.original_filename }}</span>
              <span class="flex shrink-0 items-center gap-2">
                <span :style="{ color: 'var(--color-text-tertiary)' }">{{ sizeText(item.file_size) }} · {{ parseText(item.parse_status) }}</span>
                <button
                  v-if="item.parse_status === 'parsed'"
                  class="btn btn-ghost !px-2 !py-1 text-[11px]"
                  :disabled="extracting === item.id"
                  @click="openExtracted(item)"
                >
                  {{ extracted?.id === item.id ? '收起' : extracting === item.id ? '读取中' : '识别结果' }}
                </button>
                <button
                  class="btn btn-ghost !px-2 !py-1 text-[11px]"
                  :disabled="reparsingFile === item.id"
                  @click="reparseFile(item)"
                >
                  {{ reparsingFile === item.id ? '识别中' : '重新识别' }}
                </button>
                <button class="btn btn-ghost !px-2 !py-1 text-[11px]" :disabled="downloading === item.id" @click="downloadFile(item)">
                  {{ downloading === item.id ? '下载中' : '下载' }}
                </button>
                <button
                  class="btn btn-ghost !px-2 !py-1 text-[11px]"
                  :disabled="deletingFile === item.id"
                  @click="removeFile(item)"
                >
                  {{ deletingFile === item.id ? '删除中' : '删除' }}
                </button>
              </span>
            </div>
            <div
              v-if="extracted?.id === item.id"
              class="tile"
            >
              <p
                v-if="!extracted.fields.length && !extracted.profile_fields?.length"
                class="text-[11px]"
                :style="{ color: 'var(--color-text-tertiary)' }"
              >
                {{ extracted.parse_message }}
              </p>
              <template v-else>
                <div v-if="extracted.fields.length" class="mb-2">
                  <p class="mb-1 text-[11px] font-medium" :style="{ color: 'var(--color-text-secondary)' }">指标记录</p>
                  <ul class="flex flex-col gap-1">
                    <li v-for="field in extracted.fields" :key="field.metric_code" class="flex items-center gap-2 text-[12px]">
                      <input
                        :id="`pick-${item.id}-${field.metric_code}`"
                        type="checkbox"
                        :checked="selectedCodes.includes(field.metric_code)"
                        @change="toggleCode(field.metric_code)"
                      />
                      <label :for="`pick-${item.id}-${field.metric_code}`" class="flex flex-1 cursor-pointer items-center gap-1">
                        <span>{{ field.label }}</span>
                        <span class="font-medium">{{ field.value }}</span>
                        <span :style="{ color: 'var(--color-text-tertiary)' }">{{ field.unit }}</span>
                      </label>
                      <span class="shrink-0 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ field.raw }}</span>
                    </li>
                  </ul>
                </div>
                <div v-if="extracted.profile_fields?.length" class="mb-2">
                  <p class="mb-1 text-[11px] font-medium" :style="{ color: 'var(--color-text-secondary)' }">档案字段</p>
                  <ul class="flex flex-col gap-1">
                    <li v-for="field in extracted.profile_fields" :key="field.field_key" class="flex items-center gap-2 text-[12px]">
                      <input
                        :id="`pickp-${item.id}-${field.field_key}`"
                        type="checkbox"
                        :checked="selectedProfileKeys.includes(field.field_key)"
                        @change="toggleProfileKey(field.field_key)"
                      />
                      <label :for="`pickp-${item.id}-${field.field_key}`" class="flex flex-1 cursor-pointer items-center gap-1">
                        <span>{{ field.label }}</span>
                        <span class="font-medium">{{ field.value }}</span>
                        <span :style="{ color: 'var(--color-text-tertiary)' }">{{ field.unit }}</span>
                      </label>
                      <span class="shrink-0 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ field.raw }}</span>
                    </li>
                  </ul>
                </div>
                <div class="mt-2 flex items-center justify-between gap-2">
                  <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ extracted.parse_message }}</span>
                  <button
                    class="btn btn-primary shrink-0 !px-3 !py-1 text-[11px]"
                    :disabled="applying || selectedCodes.length + selectedProfileKeys.length === 0"
                    @click="applyExtracted"
                  >
                    {{ applying ? '写入中' : `写入 ${selectedCodes.length + selectedProfileKeys.length} 项` }}
                  </button>
                </div>
              </template>
            </div>
          </li>
        </ul>
      </section>

      <section class="glass card-pad flex flex-col">
        <h2 class="card-title">隐私与授权</h2>
        <ul class="flex flex-col gap-2">
          <li
            v-for="item in consentOptions"
            :key="item.type"
            class="tile flex items-start justify-between gap-3"
          >
            <div class="min-w-0">
              <p class="text-[12px] font-medium">
                {{ item.label }}
                <span class="chip ml-1" :class="consentStatus(item.type) === 'granted' ? 'chip-active' : 'chip-muted'">
                  {{ consentStatus(item.type) === 'granted' ? '已授权' : consentStatus(item.type) === 'revoked' ? '已撤回' : '未授权' }}
                </span>
              </p>
              <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">{{ item.desc }}</p>
            </div>
            <button
              class="btn btn-ghost shrink-0 !px-2 !py-1 text-[11px]"
              @click="setConsent(item.type, consentStatus(item.type) !== 'granted')"
            >
              {{ consentStatus(item.type) === 'granted' ? '撤回' : '授权' }}
            </button>
          </li>
        </ul>
        <p class="mt-2 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
          授权与撤回都会留记录，撤回不影响历史报告的查阅
        </p>
        <details v-if="consents.length" class="mt-2">
          <summary class="cursor-pointer text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
            授权记录 {{ consents.length }} 条
          </summary>
          <ul class="mt-2 flex flex-col gap-1">
            <li v-for="item in consents" :key="item.id" class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
              {{ item.label || item.consent_type }} · {{ consentStatusText(item.consent_status) }} ·
              {{ new Date(item.consented_at).toLocaleString('zh-CN') }}
              <span v-if="item.revoked_at"> · 撤回于 {{ new Date(item.revoked_at).toLocaleString('zh-CN') }}</span>
              · 政策 {{ item.policy_version }}
            </li>
          </ul>
        </details>
      </section>
    </div>

    <section v-if="emergencies.length" class="glass card-pad">
      <div class="card-head">
        <h2 class="card-title">紧急提示记录</h2>
        <span class="text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">共 {{ emergencies.length }} 次</span>
      </div>
      <ul class="mt-2 flex flex-col gap-2">
        <li
          v-for="item in emergencies"
          :key="item.id"
          class="tile"
        >
          <p class="text-[12px]">{{ item.trigger_reason || '触发了紧急提示' }}</p>
          <p v-if="item.matched_rules.length" class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
            命中规则：{{ item.matched_rules.map((rule) => rule.label || rule.rule_id || '未命名规则').join('、') }}
          </p>
          <p class="mt-1 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
            {{ new Date(item.triggered_at).toLocaleString('zh-CN') }} · {{ item.urgency }} ·
            {{ item.response_status === 'delivered' ? '当时已提示优先就医' : `响应状态 ${item.response_status}` }}
          </p>
        </li>
      </ul>
      <p class="mt-2 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
        这里只记录对话中触发过的紧急提示，不代表诊断结论，也不改变当时的处置建议
      </p>
    </section>

  </div>
</template>

<style scoped>
/* 华为绑定三步流程：默认灰，done 打勾用主题主色，active 描边高亮 */
.huawei-step .huawei-dot {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  flex-shrink: 0;
  border-radius: 999px;
  border: 1.5px solid var(--color-border);
  background: var(--color-surface-glass);
  color: var(--color-text-tertiary);
  transition: all 160ms ease;
}

.huawei-step .huawei-line {
  flex: 1;
  height: 2px;
  background: var(--color-border);
}

.huawei-step .huawei-line.is-hidden {
  visibility: hidden;
}

.huawei-step.is-done .huawei-dot {
  border-color: var(--color-primary);
  background: var(--color-primary);
  color: var(--color-bg);
}

.huawei-step.is-done .huawei-line {
  background: var(--color-primary);
}

.huawei-step.is-active .huawei-dot {
  border-color: var(--color-primary);
  color: var(--color-primary);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--color-primary) 18%, transparent);
}

.huawei-step.is-todo .huawei-dot {
  opacity: 0.6;
}

@media (prefers-reduced-motion: reduce) {
  .huawei-step .huawei-dot {
    transition: none;
  }
}
</style>
