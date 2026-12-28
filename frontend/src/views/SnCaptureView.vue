<template>
  <div class="sn-capture">
    <div class="toolbar">
    <el-input v-model="sn" placeholder="输入 SN 搜索（留空看全部）" clearable
           style="width: 320px" @keyup.enter="load()" @clear="load()" />
  <el-date-picker v-model="dateRange" type="daterange" range-separator="至"
           start-placeholder="入库起始日" end-placeholder="入库结束日"
           value-format="YYYY-MM-DD" clearable @change="load()" />
  <el-button type="primary" @click="load()">查询</el-button>
    </div>

    <el-empty v-if="!loading && pairs.length === 0" description="暂无抓拍记录" />

    <div class="grid">
      <!-- v2.1: 一张卡片 = 同一次命中的正/反两图(按 sn+captured_at 配对) -->
      <el-card v-for="p in pairs" :key="p.key" class="cap-card" shadow="hover">
        <div class="sides">
          <div class="side-col">
            <div class="side-label">正面</div>
            <el-image v-if="p.front" :src="p.front.image_url" fit="contain" class="cap-img"
              :preview-src-list="previewList(p)" preview-teleported>
              <template #error><div class="img-error">图片加载失败</div></template>
            </el-image>
            <div v-else class="img-error cap-img">（暂无正面）</div>
          </div>
          <div class="side-col">
            <div class="side-label">背面</div>
            <el-image v-if="p.back" :src="p.back.image_url" :initial-index="p.front ? 1 : 0" fit="contain" class="cap-img"
              :preview-src-list="previewList(p)" preview-teleported>
              <template #error><div class="img-error">图片加载失败</div></template>
            </el-image>
            <div v-else class="img-error cap-img">（暂无背面）</div>
          </div>
        </div>
        <div class="meta">
      <div class="sn">{{ p.sn }}</div>
     <div class="sub">score {{ (p.front ?? p.back)?.score?.toFixed(3) }}</div>
     <div class="sub">{{ fmtTime((p.front ?? p.back)?.captured_at ?? (p.front ?? p.back)?.uploaded_at ?? null) }}</div>
        </div>
      </el-card>
    </div>
    <el-button v-if="items.length < total" :loading="loading" @click="load(true)">
      加载更多（已显示 {{ items.length }} / {{ total }} 张）
    </el-button>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from "vue"
import { captureApi, type CaptureItem } from "@/api/captures"

const sn = ref("")
const dateRange = ref<[string, string] | null>(null)
const items = ref<CaptureItem[]>([])
const loading = ref(false)
const total = ref(0)

// v2.1 正/反配对: 同一次命中 SE9 正反共用同一 captured_at, 故按 (sn, captured_at) 归组
interface CapturePair {
  key: string
  sn: string
  captured_at: string | null
  front?: CaptureItem
  back?: CaptureItem
}

const pairs = computed<CapturePair[]>(() => {
  const result: CapturePair[] = []
  const byTime = new Map<string, CapturePair[]>()
  for (const item of items.value) {
    // 同秒重复上传仍保留各自的图片。无抓拍时间时不推断两张照片属于同一设备。
    const key = item.captured_at ? `${item.sn}|${item.captured_at}` : `id:${item.id}`
    const group = byTime.get(key) ?? []
    const side = item.side ?? "front"
    let pair = group.find(p => !p[side])
    if (!pair) {
      pair = { key: String(item.id), sn: item.sn, captured_at: item.captured_at }
      group.push(pair)
      byTime.set(key, group)
      result.push(pair)
    }
    pair[side] = item
  }
  return result
})

// 预览大图列表: 正、背都放进去, 点任一张可左右切换
function previewList(p: CapturePair): string[] {
  return [p.front?.image_url, p.back?.image_url].filter((u): u is string => !!u)
}

// 时间美化(抓拍时刻, 缺失时用入库时刻)：ISO "2026-09-11T14:26:01.059158" → "2026-09-11 14:26:01"
function fmtTime(t: string | null): string {
  return t ? t.replace("T", " ").slice(0, 19) : "-"
}

let request = 0
let nextOffset = 0
let applied: { sn?: string; start?: string; end?: string } = {}

async function load(more = false) {
  const current = ++request
  if (!more) {
    applied = { sn: sn.value.trim() || undefined, start: dateRange.value?.[0], end: dateRange.value?.[1] }
  }
  loading.value = true
  try {
    const offset = more ? nextOffset : 0
    const res = await captureApi.list({ ...applied, limit: 100, offset })
    if (current !== request) return
    const previous = more ? items.value : []
    const ids = new Set(previous.map(item => item.id))
    items.value = previous.concat(res.items.filter(item => !ids.has(item.id)))
    nextOffset = offset + res.items.length
    const remaining = res.items.length ? Math.max(0, res.total - nextOffset) : 0
    total.value = items.value.length + remaining
  } finally {
    if (current === request) loading.value = false
  }
}

onMounted(() => load())
</script>

<style scoped>
.toolbar { display: flex; gap: 12px; margin-bottom: 16px; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: 16px; }
/* 正/反并排 */
.sides { display: flex; gap: 8px; }
.side-col { flex: 1; min-width: 0; }
.side-label { color: var(--text-secondary); font-size: 12px; margin-bottom: 4px; text-align: center; }
.cap-img { width: 100%; height: 180px; background: var(--bg-secondary); }
.img-error { display: flex; align-items: center; justify-content: center; height: 180px; color: var(--text-secondary); font-size: 13px; }
.meta { margin-top: 8px; }
/* SN 号用亮白大字，深色卡片上清晰可读 */
.sn { font-weight: 700; font-size: 16px; color: #ffffff; }
.sub { color: var(--text-secondary); font-size: 12px; }
</style>
