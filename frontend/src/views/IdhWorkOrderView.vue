<template>
  <div class="idh-view">
    <h2 class="page-title">IDH 工单</h2>

    <!-- 对接配置 -->
    <el-card shadow="never" class="section-card">
      <template #header>
        <div class="card-head">
          <span>协同平台配置</span>
          <el-tag size="small" :type="cfg.enabled ? 'success' : 'info'">
            {{ cfg.enabled ? '已启用' : '未启用' }}
          </el-tag>
        </div>
      </template>
      <el-form :inline="true" label-width="90px">
        <el-form-item label="平台地址">
          <el-input v-model="form.base_url" placeholder="http://<平台IP>:<端口>" style="width: 260px" />
        </el-form-item>
        <el-form-item label="工单号">
          <el-input v-model="form.wo_no" placeholder="WO-20261208-001" style="width: 200px" />
        </el-form-item>
        <el-form-item label="产测码">
          <el-input v-model="form.test_code" type="password" show-password
                    :placeholder="cfg.test_code_set ? '已配置，留空则保持不变' : '6 位数字'"
                    style="width: 200px" />
        </el-form-item>
        <el-form-item label="产品线">
          <el-select v-model="form.line" style="width: 120px">
            <el-option label="SE13" value="SE13" />
            <el-option label="A2" value="A2" />
            <el-option label="SM13" value="SM13" />
          </el-select>
        </el-form-item>
        <el-form-item label="自动回填">
          <el-switch v-model="form.auto_fill" />
        </el-form-item>
        <el-form-item label="启用对接">
          <el-switch v-model="form.enabled" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="saving" @click="saveConfig">保存配置</el-button>
        </el-form-item>
      </el-form>
      <div class="hint">
        产测码为平台唯一凭证，保存后不回显；建议启用「自动回填」，测试完成后自动上报结果。
      </div>
    </el-card>

    <!-- 工单信息 -->
    <el-card shadow="never" class="section-card">
      <template #header>
        <div class="card-head">
          <span>工单信息</span>
          <div class="head-actions">
            <el-button size="small" :loading="loading" @click="fetchOrder">拉取工单</el-button>
            <el-button size="small" type="primary" :loading="importing"
                       :disabled="!order" @click="importSns">导入待测 SN</el-button>
            <el-button size="small" type="success" :loading="filling"
                       :disabled="!cfg.test_code_set" @click="fillResults">回填测试结果</el-button>
          </div>
        </div>
      </template>

      <el-empty v-if="!order" description="点击「拉取工单」获取生产信息与待测 SN" :image-size="80" />
      <template v-else>
        <el-descriptions :column="3" border size="small">
          <el-descriptions-item label="工单号">{{ order.wo_no }}</el-descriptions-item>
          <el-descriptions-item label="IDH 生产商">{{ order.idh_id || '-' }}</el-descriptions-item>
          <el-descriptions-item label="终端客户">{{ order.customer_id || '-' }}</el-descriptions-item>
          <el-descriptions-item label="生产型号">{{ order.product_model || '-' }}</el-descriptions-item>
          <el-descriptions-item label="BOM 版本">{{ order.bom_ver || '-' }}</el-descriptions-item>
          <el-descriptions-item label="固件版本">{{ order.firmware_ver || '-' }}</el-descriptions-item>
          <el-descriptions-item label="生产数量">{{ order.production_qty ?? '-' }}</el-descriptions-item>
          <el-descriptions-item label="待测 SN">{{ order.sn_count ?? 0 }}</el-descriptions-item>
          <el-descriptions-item label="备注" :span="3">{{ order.production_notes || '-' }}</el-descriptions-item>
        </el-descriptions>

        <div v-if="order.lines && order.lines.length" class="lines">
          <span class="lines-title">物料明细：</span>
          <el-tag v-for="l in order.lines" :key="l.material_code" size="small" class="line-tag">
            {{ l.material_code }} × {{ l.qty_ordered }}
          </el-tag>
        </div>

        <div class="sn-head">
          <span>待测 SN（{{ order.sn_list.length }}）</span>
          <el-button size="small" text @click="copySns">复制全部</el-button>
        </div>
        <el-table :data="snRows" size="small" height="320">
          <el-table-column type="index" label="#" width="60" />
          <el-table-column prop="sn" label="SN" min-width="200" />
        </el-table>
      </template>
    </el-card>

    <!-- 回填结果预览 -->
    <el-card v-if="fillResult" shadow="never" class="section-card">
      <template #header><span>回填结果</span></template>
      <el-alert :title="fillResult.message" :type="fillResult.ok ? 'success' : 'error'" :closable="false">
        <div v-if="fillResult.detail">{{ fillResult.detail }}</div>
      </el-alert>
    </el-card>

    <!-- 待回传队列：断网时排队的回填报文 -->
    <el-card shadow="never" class="section-card">
      <template #header>
        <div class="card-head">
          <span>
            待回传
            <el-tag size="small" :type="outbox.pending > 0 ? 'warning' : 'success'"
                    style="margin-left: 8px">
              {{ outbox.pending }} 条
            </el-tag>
          </span>
          <div class="head-actions">
            <el-button size="small" @click="loadOutbox">刷新</el-button>
            <el-button size="small" type="primary" :loading="retrying"
                       :disabled="!outbox.pending" @click="retryOutbox">立即补传</el-button>
          </div>
        </div>
      </template>
      <div class="hint">
        产线无网络时回填报文不会丢：先存本机数据库并在这里排队，网络恢复后每 60 秒自动补传。
      </div>
      <el-empty v-if="!outbox.items.length" description="没有待回传记录" :image-size="60" />
      <el-table v-else :data="outbox.items" size="small" height="260">
        <el-table-column prop="sn" label="SN" min-width="180" />
        <el-table-column prop="status" label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'sent' ? 'success' : (row.attempts ? 'danger' : 'warning')">
              {{ row.status === 'sent' ? '已回传' : (row.attempts ? '重试中' : '待回传') }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="attempts" label="次数" width="70" />
        <el-table-column prop="next_retry_at" label="下次重试" width="160" />
        <el-table-column prop="last_error" label="失败原因" min-width="200" show-overflow-tooltip />
      </el-table>
    </el-card>
  </div>
</template>

<script setup lang="ts">
defineOptions({ name: 'IdhWorkOrderView' })
import { ref, reactive, computed, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import http from '@/api/http'

const cfg = ref<any>({ enabled: false, base_url: '', wo_no: '', test_code_set: false, auto_fill: true, line: 'SE13' })
const form = reactive({ enabled: false, base_url: '', wo_no: '', test_code: '', auto_fill: true, line: 'SE13' })
const saving = ref(false)
const loading = ref(false)
const importing = ref(false)
const filling = ref(false)
const order = ref<any>(null)
const fillResult = ref<any>(null)

// 待回传队列（断网排队 + 自动补传）
const outbox = reactive<any>({ pending: 0, sent: 0, items: [] })
const retrying = ref(false)

const snRows = computed(() => (order.value?.sn_list || []).map((sn: string) => ({ sn })))

// 统一取后端 detail：axios 错误体在 error.response.data.detail
function errMsg(e: any, fallback: string) {
  return e?.response?.data?.detail || e?.message || fallback
}

function applyCfg(c: any) {
  cfg.value = c || {}
  form.enabled = !!c?.enabled
  form.base_url = c?.base_url || ''
  form.wo_no = c?.wo_no || ''
  form.test_code = ''
  form.auto_fill = c?.auto_fill !== false
  form.line = c?.line || 'SE13'
}

async function loadConfig() {
  try {
    applyCfg(await http.get('/idh/config', { silent: true } as any))
  } catch (e) {}
}

async function saveConfig() {
  saving.value = true
  try {
    const payload: any = { ...form }
    if (!payload.test_code) delete payload.test_code
    applyCfg(await http.post('/idh/config', payload, { silent: true } as any))
    ElMessage.success('配置已保存')
  } catch (e: any) {
    ElMessage.error(errMsg(e, '保存失败'))
  } finally {
    saving.value = false
  }
}

async function fetchOrder() {
  loading.value = true
  fillResult.value = null
  try {
    const res: any = await http.post('/idh/work-order', {}, { timeout: 30000, silent: true } as any)
    order.value = res.data
    ElMessage.success(`工单 ${res.data.wo_no}，待测 ${res.data.sn_count} 个 SN`)
  } catch (e: any) {
    ElMessage.error(errMsg(e, '拉取工单失败'))
  } finally {
    loading.value = false
  }
}

async function importSns() {
  importing.value = true
  try {
    const res: any = await http.post('/idh/import', {}, { timeout: 60000, silent: true } as any)
    ElMessage.success(res.data?.message || '导入完成')
  } catch (e: any) {
    ElMessage.error(errMsg(e, '导入失败'))
  } finally {
    importing.value = false
  }
}

async function fillResults() {
  filling.value = true
  fillResult.value = null
  try {
    const res: any = await http.post('/idh/fill', {}, { timeout: 60000, silent: true } as any)
    fillResult.value = { ok: true, message: res.message || '回填成功',
                         detail: res.data?.updated ? `已回填 ${res.data.updated} 个 SN` : '' }
    ElMessage.success('回填成功')
  } catch (e: any) {
    const msg = errMsg(e, '回填失败')
    fillResult.value = { ok: false, message: msg, detail: '' }
    ElMessage.error(msg)
  } finally {
    filling.value = false
  }
}

async function loadOutbox() {
  try {
    const res: any = await http.get('/idh/outbox', { silent: true } as any)
    outbox.pending = res?.pending ?? 0
    outbox.sent = res?.sent ?? 0
    outbox.items = res?.items || []
  } catch (e: any) {
    // 队列读不到不影响主流程，静默失败
  }
}

async function retryOutbox() {
  retrying.value = true
  try {
    const res: any = await http.post('/idh/outbox/retry', {}, { timeout: 60000, silent: true } as any)
    const d = res?.data || {}
    ElMessage.success(d.message || `补传完成：成功 ${d.sent ?? 0}，失败 ${d.failed ?? 0}`)
    await loadOutbox()
  } catch (e: any) {
    ElMessage.error(errMsg(e, '补传失败'))
  } finally {
    retrying.value = false
  }
}

function copySns() {
  const text = (order.value?.sn_list || []).join('\n')
  if (!text) return
  navigator.clipboard?.writeText(text).then(
    () => ElMessage.success('SN 列表已复制'),
    () => ElMessage.warning('复制失败，请手动选择'),
  )
}

onMounted(() => {
  loadConfig()
  loadOutbox()
})
</script>

<style scoped>
.idh-view { max-width: 1400px; margin: 0 auto; }
.page-title { font-size: 24px; margin-bottom: 16px; }
.section-card { margin-bottom: 16px; background-color: var(--bg-card); border-color: var(--border-color); }
.card-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.head-actions { display: flex; align-items: center; gap: 8px; }
.hint { font-size: 12px; color: var(--text-secondary); }
.lines { margin: 12px 0; display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.lines-title { font-size: 13px; color: var(--text-secondary); }
.line-tag { margin-right: 4px; }
.sn-head { display: flex; align-items: center; justify-content: space-between; margin: 12px 0 8px; font-weight: 600; }
</style>
