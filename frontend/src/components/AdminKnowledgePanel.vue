<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { adminApi, type KnowledgeSourcePayload } from '@/api'
import type { AdminKnowledgeDetail, KnowledgeSource } from '@/api/types'
import { useToastStore } from '@/stores/toast'

/**
 * 知识库管理面板。左侧资料清单、右侧编辑区，一屏内完成增删改与索引重建。
 *
 * 三件事只有后台能做：新建资料、停用资料（archived 不进索引）、删除资料。
 * 保存后后端会重建检索单例，所以改完不需要重启后端就能被检索到。
 */
const toast = useToastStore()

const DIMENSIONS = [
  { key: 'cardiovascular', label: '心血管' },
  { key: 'metabolic', label: '代谢' },
  { key: 'sleep', label: '睡眠与疲劳' },
  { key: 'mental', label: '心理' },
  { key: 'lifestyle', label: '生活方式' },
  { key: 'common', label: '通用' },
]

const DOCUMENT_TYPES = [
  { key: 'guideline', label: '指南' },
  { key: 'technical_guideline', label: '技术指南' },
  { key: 'consensus', label: '共识' },
  { key: 'standard', label: '标准' },
  { key: 'review', label: '综述' },
]

const items = ref<KnowledgeSource[]>([])
const chunks = ref(0)
const total = ref(0)
const keyword = ref('')
const statusFilter = ref('')
const selected = ref<KnowledgeSource | null>(null)
const detail = ref<AdminKnowledgeDetail | null>(null)
const loading = ref(true)
const saving = ref(false)
const busyId = ref('')
const failed = ref(false)
const creating = ref(false)
const importing = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

const blankForm = () => ({
  source_id: '',
  title: '',
  issuing_org: '',
  document_type: 'guideline',
  version: '',
  publish_date: '',
  effective_status: 'active' as 'active' | 'archived',
  applicable_population: 'adult',
  dimensions: ['common'] as string[],
  original_url: '',
  license_note: '',
  body: '',
})

const form = ref(blankForm())

const activeCount = computed(() => items.value.filter((item) => item.effective_status === 'active').length)
const archivedCount = computed(() => items.value.filter((item) => item.effective_status === 'archived').length)
const originalUrl = computed(() => {
  const value = form.value.original_url.trim()
  return /^https?:\/\//.test(value) ? value : ''
})

function msg(reason: unknown): string {
  return reason instanceof Error ? reason.message : '操作失败'
}

function dimensionLabels(keys: string[]): string {
  return keys.map((key) => DIMENSIONS.find((item) => item.key === key)?.label || key).join('、')
}

async function load() {
  loading.value = true
  failed.value = false
  try {
    const data = await adminApi.knowledgeSources({
      keyword: keyword.value || undefined,
      effective_status: statusFilter.value || undefined,
    })
    items.value = data.items
    chunks.value = data.chunks
    total.value = data.total
  } catch (error) {
    failed.value = true
    toast.error(msg(error))
  } finally {
    loading.value = false
  }
}

async function openItem(item: KnowledgeSource) {
  creating.value = false
  selected.value = item
  detail.value = null
  busyId.value = item.source_id
  try {
    const data = await adminApi.knowledgeDetail(item.source_id)
    detail.value = data
    const meta = data.meta as Record<string, unknown>
    form.value = {
      source_id: item.source_id,
      title: String(meta.title || item.title),
      issuing_org: String(meta.issuing_org || ''),
      document_type: String(meta.document_type || 'guideline'),
      version: meta.version == null ? '' : String(meta.version),
      publish_date: meta.publish_date ? String(meta.publish_date).slice(0, 10) : '',
      effective_status: (meta.effective_status === 'archived' ? 'archived' : 'active') as 'active' | 'archived',
      applicable_population: String(meta.applicable_population || 'adult'),
      dimensions: Array.isArray(meta.dimensions) && meta.dimensions.length ? [...(meta.dimensions as string[])] : ['common'],
      original_url: meta.original_url ? String(meta.original_url) : '',
      license_note: meta.license_note ? String(meta.license_note) : '',
      body: data.body,
    }
  } catch (error) {
    toast.error(msg(error))
  } finally {
    busyId.value = ''
  }
}

function startCreate() {
  selected.value = null
  detail.value = null
  creating.value = true
  form.value = blankForm()
}

function pickImport() {
  fileInput.value?.click()
}

async function importMarkdown(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  importing.value = true
  try {
    const created = await adminApi.importKnowledge(file)
    toast.success(`已导入 ${created.source_id}`)
    await load()
    await openItem(created)
  } catch (error) {
    toast.error(msg(error))
  } finally {
    importing.value = false
    input.value = ''
  }
}

function cancelEdit() {
  selected.value = null
  detail.value = null
  creating.value = false
  form.value = blankForm()
}

function toggleDimension(key: string) {
  const current = form.value.dimensions
  if (current.includes(key)) {
    form.value.dimensions = current.filter((item) => item !== key)
    if (!form.value.dimensions.length) form.value.dimensions = ['common']
  } else {
    form.value.dimensions = [...current.filter((item) => item !== 'common'), key]
  }
}

function payloadOf(): KnowledgeSourcePayload {
  return {
    source_id: form.value.source_id.trim(),
    title: form.value.title.trim(),
    issuing_org: form.value.issuing_org.trim() || null,
    document_type: form.value.document_type,
    version: form.value.version.trim() || null,
    publish_date: form.value.publish_date || null,
    effective_status: form.value.effective_status,
    applicable_population: form.value.applicable_population.trim() || 'adult',
    dimensions: form.value.dimensions,
    original_url: form.value.original_url.trim() || null,
    license_note: form.value.license_note.trim() || null,
    body: form.value.body,
  }
}

async function save() {
  if (saving.value) return
  const payload = payloadOf()
  if (creating.value) {
    if (!/^[A-Za-z][A-Za-z0-9_]{2,63}$/.test(payload.source_id)) {
      toast.error('资料编号只能由字母、数字、下划线组成，字母开头，3 到 64 位')
      return
    }
  }
  if (!payload.title) {
    toast.error('标题不能为空')
    return
  }
  if (payload.body.trim().length < 40) {
    toast.error('正文至少 40 个字，太短的内容检索不到')
    return
  }

  saving.value = true
  try {
    if (creating.value) {
      const created = await adminApi.createKnowledge(payload)
      toast.success('资料已入库')
      await load()
      await openItem(created)
    } else if (selected.value) {
      await adminApi.updateKnowledge(selected.value.source_id, payload)
      toast.success('资料已更新')
      await load()
      const refreshed = items.value.find((item) => item.source_id === selected.value!.source_id)
      if (refreshed) await openItem(refreshed)
    }
  } catch (error) {
    toast.error(msg(error))
  } finally {
    saving.value = false
  }
}

async function toggleStatus(item: KnowledgeSource) {
  const next = item.effective_status === 'active' ? 'archived' : 'active'
  busyId.value = item.source_id
  try {
    await adminApi.updateKnowledge(item.source_id, { effective_status: next })
    items.value = items.value.map((row) =>
      row.source_id === item.source_id ? { ...row, effective_status: next } : row,
    )
    if (selected.value?.source_id === item.source_id) form.value.effective_status = next
    toast.success(next === 'archived' ? '已停用，不再参与检索' : '已启用，可以参与检索')
  } catch (error) {
    toast.error(msg(error))
  } finally {
    busyId.value = ''
  }
}

async function remove(item: KnowledgeSource) {
  const confirmId = window.prompt(`删除资料「${item.title}」会删掉文件与台账，不可恢复。请输入资料编号确认：`)
  if (confirmId === null) return
  if (confirmId !== item.source_id) {
    toast.error('资料编号不匹配，未删除')
    return
  }
  busyId.value = item.source_id
  try {
    await adminApi.deleteKnowledge(item.source_id)
    toast.success(`${item.source_id} 已删除`)
    if (selected.value?.source_id === item.source_id) cancelEdit()
    await load()
  } catch (error) {
    toast.error(msg(error))
  } finally {
    busyId.value = ''
  }
}

async function reindex() {
  busyId.value = '__reindex__'
  try {
    const data = await adminApi.reindexKnowledge()
    chunks.value = data.chunks
    toast.success(`索引已重建，当前 ${data.chunks} 个切片`)
    await load()
  } catch (error) {
    toast.error(msg(error))
  } finally {
    busyId.value = ''
  }
}

onMounted(load)
</script>

<template>
  <div class="grid min-w-0 gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)]">
    <section class="glass card-pad-sm flex min-w-0 flex-col">
      <div class="flex flex-wrap items-center gap-2">
        <input v-model="keyword" class="field w-[150px]" placeholder="编号或标题" @keyup.enter="load" />
        <select v-model="statusFilter" class="field w-[104px]" @change="load">
          <option value="">全部状态</option>
          <option value="active">启用</option>
          <option value="archived">已停用</option>
        </select>
        <button class="btn btn-ghost" type="button" :disabled="loading" @click="load">刷新</button>
        <button class="btn btn-ghost" type="button" :disabled="importing" @click="pickImport">
          {{ importing ? '导入中' : '导入 Markdown' }}
        </button>
        <input
          ref="fileInput"
          class="hidden"
          type="file"
          accept=".md,.markdown"
          @change="importMarkdown"
        />
        <button class="btn btn-primary ml-auto" type="button" @click="startCreate">新建资料</button>
      </div>

      <div class="mt-3 flex flex-wrap items-center gap-2 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
        <span>共 {{ total }} 份</span>
        <span>启用 {{ activeCount }}</span>
        <span>停用 {{ archivedCount }}</span>
        <span>索引切片 {{ chunks }}</span>
        <button class="btn btn-ghost !px-2 !py-0.5 text-[11px]" type="button" :disabled="busyId === '__reindex__'" @click="reindex">
          重建索引
        </button>
      </div>

      <div v-if="loading" class="mt-4 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">加载中</div>
      <div v-else-if="failed" class="mt-4 flex items-center gap-2 text-[12px]" :style="{ color: 'var(--color-text-secondary)' }">
        资料清单读取失败
        <button class="btn btn-ghost !px-2 !py-1 text-[11px]" type="button" @click="load">重试</button>
      </div>
      <div v-else-if="!items.length" class="mt-6 text-[12px]" :style="{ color: 'var(--color-text-tertiary)' }">
        没有匹配的资料。知识库为空时评估解释会缺少依据。
      </div>
      <div v-else class="scroll-thin mt-3 flex max-h-[calc(100vh-260px)] min-h-0 flex-col gap-1.5 overflow-y-auto pr-1">
        <button
          v-for="item in items"
          :key="item.source_id"
          type="button"
          class="list-item flex w-full flex-col gap-1 rounded-[14px] border px-3 py-2 text-left transition-colors"
          :class="{ 'is-selected': selected?.source_id === item.source_id }"
          @click="openItem(item)"
        >
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-[13px] font-medium">{{ item.title }}</span>
            <span class="chip" :class="item.effective_status === 'active' ? 'chip-active' : 'chip-muted'">
              {{ item.effective_status === 'active' ? '启用' : '停用' }}
            </span>
          </div>
          <div class="flex flex-wrap items-center gap-2 text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
            <span>{{ item.source_id }}</span>
            <span>{{ item.issuing_org }}</span>
            <span>{{ item.version || '未标版本' }}</span>
            <span>{{ dimensionLabels(item.dimensions) }}</span>
            <span v-if="item.publish_date">发布 {{ item.publish_date }}</span>
            <span>入库 {{ new Date(item.import_date).toLocaleDateString('zh-CN') }}</span>
          </div>
        </button>
      </div>
    </section>

    <section class="glass card-pad-sm min-w-0">
      <div v-if="!creating && !selected" class="flex h-full flex-col items-center justify-center gap-2 py-16 text-center">
        <p class="text-[13px]" :style="{ color: 'var(--color-text-secondary)' }">从左侧选一份资料来修改</p>
        <p class="max-w-[320px] text-[11px]" :style="{ color: 'var(--color-text-tertiary)' }">
          新建的资料会立即写入 knowledge 目录并进入检索索引，评估时可以直接引用。
        </p>
      </div>

      <div v-else class="flex flex-col gap-3">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <span class="text-[13px] font-semibold">{{ creating ? '新建资料' : '编辑资料' }}</span>
          <div class="flex flex-wrap gap-2">
            <span v-if="detail" class="chip">{{ detail.indexable_chunks }} 个可检索章节</span>
            <button class="btn btn-ghost !px-3 !py-1 text-[12px]" type="button" @click="cancelEdit">收起</button>
          </div>
        </div>

        <div class="grid gap-2 sm:grid-cols-2">
          <div>
            <label class="label" for="kb-id">资料编号</label>
            <input id="kb-id" v-model="form.source_id" class="field" :disabled="!creating" placeholder="KB_CN_XXX" />
          </div>
          <div>
            <label class="label" for="kb-title">标题</label>
            <input id="kb-title" v-model="form.title" class="field" />
          </div>
          <div>
            <label class="label" for="kb-org">发布机构</label>
            <input id="kb-org" v-model="form.issuing_org" class="field" />
          </div>
          <div>
            <label class="label" for="kb-version">版本</label>
            <input id="kb-version" v-model="form.version" class="field" placeholder="2024" />
          </div>
          <div>
            <label class="label" for="kb-type">资料类型</label>
            <select id="kb-type" v-model="form.document_type" class="field">
              <option v-for="item in DOCUMENT_TYPES" :key="item.key" :value="item.key">{{ item.label }}</option>
            </select>
          </div>
          <div>
            <label class="label" for="kb-date">发布日期</label>
            <input id="kb-date" v-model="form.publish_date" class="field" type="date" />
          </div>
          <div>
            <label class="label" for="kb-status">状态</label>
            <select id="kb-status" v-model="form.effective_status" class="field">
              <option value="active">启用（参与检索）</option>
              <option value="archived">停用（不参与检索）</option>
            </select>
          </div>
          <div>
            <label class="label" for="kb-url">原文链接</label>
            <input id="kb-url" v-model="form.original_url" class="field" placeholder="可留空" />
            <a
              v-if="originalUrl"
              :href="originalUrl"
              target="_blank"
              rel="noreferrer"
              class="mt-1 inline-block text-[11px]"
              :style="{ color: 'var(--color-info)' }"
            >打开原文</a>
          </div>
        </div>

        <details v-if="detail?.sections?.length" class="rounded-[14px] border px-3 py-2" :style="{ borderColor: 'var(--color-border)' }">
          <summary class="cursor-pointer text-[12px] font-medium">
            章节 {{ detail.sections.length }} 节，可检索 {{ detail.indexable_chunks }} 节
          </summary>
          <ul class="mt-2 flex flex-col gap-1">
            <li v-for="section in detail.sections" :key="section.chapter" class="flex items-center justify-between gap-2 text-[11px]">
              <span class="truncate">{{ section.chapter || '（没有二级标题的正文）' }}</span>
              <span class="chip shrink-0" :class="section.indexable ? 'chip-active' : 'chip-muted'">
                {{ section.indexable ? '入索引' : '跳过' }}
              </span>
            </li>
          </ul>
        </details>

        <div>
          <label class="label">适用维度</label>
          <div class="flex flex-wrap gap-2">
            <button
              v-for="item in DIMENSIONS"
              :key="item.key"
              type="button"
              class="chip chip-btn"
              :class="{ 'is-selected': form.dimensions.includes(item.key) }"
              :aria-pressed="form.dimensions.includes(item.key)"
              @click="toggleDimension(item.key)"
            >
              {{ item.label }}
            </button>
          </div>
        </div>

        <div>
          <label class="label" for="kb-note">授权说明</label>
          <input id="kb-note" v-model="form.license_note" class="field" placeholder="例如：仅摘录要点，数值以原文为准" />
        </div>

        <div>
          <label class="label" for="kb-body">正文（用 ## 分章节，每节会成为一个检索切片）</label>
          <textarea
            id="kb-body"
            v-model="form.body"
            class="field h-[240px] resize-y font-mono text-[12px]"
            placeholder="## 章节标题

这一节的内容……"
          />
        </div>

        <div class="flex flex-wrap gap-2">
          <button class="btn btn-primary" type="button" :disabled="saving" @click="save">
            {{ saving ? '保存中' : creating ? '创建并入库' : '保存修改' }}
          </button>
          <button
            v-if="selected"
            class="btn btn-ghost"
            type="button"
            :disabled="busyId === selected.source_id"
            @click="toggleStatus(selected)"
          >
            {{ selected.effective_status === 'active' ? '停用这份资料' : '重新启用' }}
          </button>
          <button
            v-if="selected"
            class="btn btn-danger"
            type="button"
            :disabled="busyId === selected.source_id"
            @click="remove(selected)"
          >
            删除
          </button>
        </div>
      </div>
    </section>
  </div>
</template>