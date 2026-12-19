<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { consentApi, profileApi } from '@/api'
import type { ConsentRecord, EmergencyEvent, Profile } from '@/api/types'
import AccountSettings from '@/components/AccountSettings.vue'
import AppIcon from '@/components/AppIcon.vue'
import { useToastStore } from '@/stores/toast'
import { ageSource, buildProfilePatch, formFromProfile } from '@/views/profileLogic'

const toast = useToastStore()
const profile = ref<Profile | null>(null)
const consents = ref<ConsentRecord[]>([])
const emergencies = ref<EmergencyEvent[]>([])
const busy = ref(false)
const deletingHistory = ref('')
const ageInfo = computed(() => (profile.value ? ageSource(profile.value) : { text: '', hint: '' }))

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
  sleep_latency_min: '',
  apnea_suspected: '',
  daytime_sleepiness: '',
  phq2_score: '',
  phq9_score: '',
  stress_level: '',
  function_impaired: '',
  exercise_days: '',
  sedentary_hours: '',
  smoking_status: '',
  drinking_frequency: '',
  salt_intake_high: '',
  sugary_drinks_daily: '',
  vegetable_servings: '',
})

const history = ref({
  history_type: 'personal',
  condition_code: 'hypertension',
  custom_label: '',
  description: '',
})
const historyBusy = ref(false)

// 自定义选项的哨兵值。选到它时展示输入框，提交时把编码包成 custom:<原话>
const CUSTOM_OPTION = '__custom__'
const CUSTOM_PREFIX = 'custom:'
const isCustomHistory = computed(() => history.value.condition_code === CUSTOM_OPTION)

// 与后端 tools/histories.HISTORY_CODES 同一份编码。
// chd / stroke / cvd 三项被规则引擎直接消费，只许加不许改口径
const conditions = [
  { code: 'hypertension', label: '高血压' },
  { code: 'diabetes', label: '糖尿病' },
  { code: 'dyslipidemia', label: '血脂异常' },
  { code: 'chd', label: '冠心病' },
  { code: 'stroke', label: '脑卒中' },
  { code: 'cvd', label: '心血管疾病' },
  { code: 'fatty_liver', label: '脂肪肝' },
  { code: 'ckd', label: '慢性肾脏病' },
  { code: 'hyperuricemia', label: '高尿酸血症' },
  { code: 'gout', label: '痛风' },
  { code: 'copd', label: '慢性阻塞性肺疾病' },
  { code: 'asthma', label: '哮喘' },
  { code: 'thyroid', label: '甲状腺疾病' },
  { code: 'osteoporosis', label: '骨质疏松' },
  { code: 'anemia', label: '贫血' },
  { code: 'arrhythmia', label: '心律失常' },
  { code: 'heart_failure', label: '心力衰竭' },
  { code: 'gastric_ulcer', label: '消化性溃疡' },
  { code: 'gastritis', label: '慢性胃炎' },
  { code: 'depression', label: '抑郁障碍' },
  { code: 'anxiety', label: '焦虑障碍' },
  { code: 'sleep_apnea', label: '睡眠呼吸暂停' },
]

// 口语别名与规范名的对照。用途只有一个：给用户一条建议，不自动改写
const historyAliases: Record<string, string> = {
  高血压病: 'hypertension',
  血压高: 'hypertension',
  血糖高: 'diabetes',
  血脂高: 'dyslipidemia',
  高血脂: 'dyslipidemia',
  心梗: 'chd',
  心肌梗死: 'chd',
  脑梗: 'stroke',
  中风: 'stroke',
  尿酸高: 'hyperuricemia',
  慢阻肺: 'copd',
  甲减: 'thyroid',
  甲亢: 'thyroid',
  甲亢甲减: 'thyroid',
  心律不齐: 'arrhythmia',
  心衰: 'heart_failure',
  胃溃疡: 'gastric_ulcer',
  胃炎: 'gastritis',
  抑郁症: 'depression',
  焦虑症: 'anxiety',
}

// 自定义病名对应的规范建议。找不到就返回 null，不猜
const historySuggestion = computed(() => {
  const name = history.value.custom_label.trim()
  if (!name) return null
  const direct = conditions.find((item) => item.code === name || item.label === name)
  if (direct) return direct
  const alias = historyAliases[name]
  if (alias) return conditions.find((item) => item.code === alias) || null
  // 「高血压二期」这类带后缀的说法，用包含关系认主干
  const contains = conditions.find((item) => item.label.length >= 3 && (name.includes(item.label) || item.label.includes(name)))
  if (contains) return contains
  for (const [aliasName, code] of Object.entries(historyAliases)) {
    if (aliasName.length >= 3 && (name.includes(aliasName) || aliasName.includes(name))) {
      return conditions.find((item) => item.code === code) || null
    }
  }
  return null
})

function useSuggestedName() {
  const suggestion = historySuggestion.value
  if (!suggestion) return
  history.value.condition_code = suggestion.code
  history.value.custom_label = ''
}

function historyLabel(item: { condition_code: string; condition_label?: string | null }): string {
  // 自定义条目展示的是用户原话，不是 custom: 前缀；老数据没 label 时剥掉前缀顶
  if (item.condition_code.startsWith(CUSTOM_PREFIX)) {
    return (item.condition_label || '').trim() || item.condition_code.slice(CUSTOM_PREFIX.length)
  }
  return conditions.find((entry) => entry.code === item.condition_code)?.label || item.condition_code
}

async function load() {
  try {
    const [data, consentList, emergencyList] = await Promise.all([
      profileApi.get(),
      consentApi.list(),
      // 急救事件是附加信息，读不到不该把整个档案页拖成空白
      profileApi.emergencyEvents().catch(() => []),
    ])
    profile.value = data
    consents.value = consentList
    emergencies.value = emergencyList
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
  let code = history.value.condition_code
  let label: string | undefined
  if (code === CUSTOM_OPTION) {
    const spoken = history.value.custom_label.trim()
    if (!spoken) {
      toast.error('先写下你的说法，哪怕不规范也可以')
      return
    }
    // 用户没点「改用规范名」时，原话原样落库。这是「被拒绝按原话保留」的手工录入落点
    code = CUSTOM_PREFIX + spoken
    label = spoken
  }
  const targetText = history.value.history_type === 'family' ? '家族' : '本人'
  const condText = label || conditions.find((c) => c.code === code)?.label || code
  if (!window.confirm(`确认将「${targetText} · ${condText}」写入既往史？既往史会直接影响后续健康风险评估。`)) {
    return
  }
  historyBusy.value = true
  try {
    await profileApi.addHistory({
      history_type: history.value.history_type,
      condition_code: code,
      condition_label: label,
      description: history.value.description || undefined,
    })
    history.value.description = ''
    history.value.custom_label = ''
    toast.success('已记录')
    await load()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '记录失败')
  } finally {
    historyBusy.value = false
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

onMounted(load)
</script>

<template>
  <div class="flex flex-col gap-3">
    <section class="glass card-pad">
      <div class="page-head">
        <div class="min-w-0">
          <h1 class="page-title">个人中心</h1>
          <p class="page-subtitle">档案修改会保留历史快照，历史评估按当时的档案计算</p>
        </div>
        <div class="flex items-center gap-2">
          <span v-if="profile?.bmi" class="chip">BMI {{ profile.bmi }}</span>
          <span v-if="profile?.age" class="chip">{{ profile.age }} 岁</span>
        </div>
      </div>
    </section>

    <div class="grid items-stretch gap-3">
      <section class="glass card-pad">
        <div class="card-head">
          <h2 class="card-title">头像与昵称</h2>
        </div>
        <div class="flex-1">
          <AccountSettings />
        </div>
      </section>
    </div>

    <div class="grid items-stretch gap-3 xl:grid-cols-2">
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
          <div>
            <label class="label" for="salt-high">口味偏咸</label>
            <select id="salt-high" v-model="form.salt_intake_high" class="field">
              <option value="">未填写</option>
              <option value="false">否</option>
              <option value="true">是</option>
            </select>
          </div>
          <div>
            <label class="label" for="sugary-drinks">每日含糖饮料 杯</label>
            <input id="sugary-drinks" v-model="form.sugary_drinks_daily" class="field" inputmode="numeric" />
          </div>
          <div>
            <label class="label" for="vegetable-servings">每日蔬菜份数</label>
            <input id="vegetable-servings" v-model="form.vegetable_servings" class="field" inputmode="numeric" />
          </div>
        </div>

        <h2 class="card-title mt-5">睡眠与心理</h2>
        <p class="text-[11px]" style="color: var(--color-text-tertiary)">
          用于睡眠与心理维度的风险评估，不确定的项留空即可，不会按默认值猜测。
        </p>
        <div class="mt-3 grid gap-3 sm:grid-cols-2">
          <div>
            <label class="label" for="sleep-latency">入睡耗时 分钟</label>
            <input id="sleep-latency" v-model="form.sleep_latency_min" class="field" inputmode="numeric" />
          </div>
          <div>
            <label class="label" for="daytime-sleepiness">日间困倦程度</label>
            <select id="daytime-sleepiness" v-model="form.daytime_sleepiness" class="field">
              <option value="">未填写</option>
              <option value="low">不明显</option>
              <option value="moderate">轻中度</option>
              <option value="high">明显</option>
            </select>
          </div>
          <div>
            <label class="label" for="apnea">打鼾或睡眠呼吸暂停</label>
            <select id="apnea" v-model="form.apnea_suspected" class="field">
              <option value="">未填写</option>
              <option value="false">否</option>
              <option value="true">是</option>
            </select>
          </div>
          <div>
            <label class="label" for="stress">压力感受</label>
            <select id="stress" v-model="form.stress_level" class="field">
              <option value="">未填写</option>
              <option value="low">低</option>
              <option value="moderate">中等</option>
              <option value="high">高</option>
            </select>
          </div>
          <div>
            <label class="label" for="phq2">PHQ-2 得分 0-6</label>
            <input id="phq2" v-model="form.phq2_score" class="field" inputmode="numeric" />
          </div>
          <div>
            <label class="label" for="phq9">PHQ-9 得分 0-27</label>
            <input id="phq9" v-model="form.phq9_score" class="field" inputmode="numeric" />
          </div>
          <div>
            <label class="label" for="function-impaired">情绪影响工作或学习</label>
            <select id="function-impaired" v-model="form.function_impaired" class="field">
              <option value="">未填写</option>
              <option value="false">否</option>
              <option value="true">是</option>
            </select>
          </div>
        </div>

        <button class="btn btn-primary mt-4 self-start" :disabled="busy" @click="save">{{ busy ? '保存中' : '保存档案' }}</button>
      </section>

      <section class="glass card-pad">
        <h2 class="card-title">既往史</h2>
        <p class="text-[11px]" style="color: var(--color-text-tertiary)">
          记的是已经确诊的病，不是这次的症状。病史里的冠心病、脑卒中、心血管疾病会直接影响评估结论。
        </p>

        <div class="mt-3 grid gap-2 sm:grid-cols-[110px_1fr]">
          <select v-model="history.history_type" class="field" aria-label="记录对象">
            <option value="personal">本人</option>
            <option value="family">家族</option>
          </select>
          <!-- 选项按常见慢病在前；最后一档是自定义，选了才出现输入框 -->
          <select v-model="history.condition_code" class="field" aria-label="病名">
            <option v-for="item in conditions" :key="item.code" :value="item.code">{{ item.label }}</option>
            <option :value="CUSTOM_OPTION">其他（自己填）</option>
          </select>
        </div>

        <input
          v-if="isCustomHistory"
          v-model="history.custom_label"
          class="field mt-2"
          maxlength="64"
          placeholder="按你平常的说法写，例如「甲状腺结节术后」"
        />
        <!-- 自定义病名有规范名时给一条建议，改不改由用户点，默认不改 -->
        <div
          v-if="isCustomHistory && historySuggestion"
          class="mt-2 rounded-[8px] p-2 text-[11px]"
          style="background: var(--color-surface); border: 1px solid var(--color-border)"
        >
          规范名是「{{ historySuggestion.label }}」。用规范名可以对齐评估口径，但你的说法也会照原样保留。
          <button class="btn btn-ghost !px-2 !py-0.5 text-[11px]" type="button" @click="useSuggestedName">
            改用「{{ historySuggestion.label }}」
          </button>
        </div>
        <input v-model="history.description" class="field mt-2" placeholder="补充说明，可留空" />
        <button class="btn btn-ghost mt-2" :disabled="historyBusy" @click="addHistory">
          {{ historyBusy ? '添加中' : '添加记录' }}
        </button>

        <ul class="mt-3 flex flex-col gap-1">
          <li v-for="item in profile?.medical_histories || []" :key="item.id" class="flex items-center justify-between gap-2 text-[12px]">
            <span>
              {{ item.history_type === 'family' ? '家族' : item.history_type === 'allergy' ? '过敏' : '本人' }} ·
              {{ historyLabel(item) }}
              <span v-if="item.description" style="color: var(--color-text-tertiary)"> · {{ item.description }}</span>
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
        <p v-if="!(profile?.medical_histories || []).length" class="mt-2 text-[11px]" style="color: var(--color-text-tertiary)">
          还没有记录。也可以直接在对话里说「我有高血压，我爸有糖尿病」，AI 会认出来，等你确认后再记。
        </p>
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
          基础对话、评估与指标录入可在未单独留痕时直接使用；此处用于显式记录你的授权偏好与变更日志，撤回不影响历史报告的查阅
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
