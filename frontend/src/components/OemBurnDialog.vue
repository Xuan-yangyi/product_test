<template>
  <el-dialog
    :model-value="modelValue"
    title="OEM 烧录（SE13）"
    width="92%"
    top="4vh"
    :close-on-click-modal="false"
    class="oem-dialog"
    @update:model-value="(v: boolean) => emit('update:modelValue', v)"
    @open="onOpen"
  >
    <div class="oem-body">
      <!-- 参数区 -->
      <div class="oem-params">
        <el-form :inline="true" size="small">
          <el-form-item label="设备">
            <el-tag type="info">{{ deviceIp || '未选择' }}</el-tag>
          </el-form-item>
          <el-form-item label="产品线">
            <el-tag type="warning">{{ line }}</el-tag>
          </el-form-item>
          <el-form-item label="产品类型">
            <el-select v-model="form.product_type" style="width: 220px" @change="onProductTypeChange">
              <el-option v-for="p in productTypes" :key="p.code" :label="`${p.code} ${p.label}`" :value="p.code" />
            </el-select>
          </el-form-item>
          <el-form-item label="MODULE_TYPE">
            <el-input v-model="form.module_type" style="width: 200px" placeholder="如 S64-A0-A3-10" />
          </el-form-item>
          <el-form-item label="DTS_TYPE">
            <el-select v-model="form.dts_type" filterable allow-create style="width: 240px" placeholder="选择或输入">
              <el-option-group v-for="(list, g) in dtsGroups" :key="g" :label="g">
                <el-option v-for="d in list" :key="d" :label="d" :value="d" />
              </el-option-group>
            </el-select>
          </el-form-item>
          <el-form-item>
            <el-button @click="switchDts" :loading="dtsLoading" :disabled="!deviceIp || !form.dts_type">
              仅切换 DTS
            </el-button>
          </el-form-item>
        </el-form>
        <div class="fixed-line">
          固定值：VENDER <b>{{ rules.fixed?.vender || 'SOPHGO' }}</b> ·
          HW_VERSION <b>{{ currentProduct?.hw_version || 'V1.0' }}</b> ·
          PRODUCT <b>{{ currentProduct?.product || 'SE13' }}</b> ·
          CHIP <b>{{ currentProduct?.chip || 'CV84X6' }}</b>
        </div>
        <el-alert v-if="hasExistingSn" type="warning" :closable="false" show-icon
                  title="该设备已烧录过 SN" style="margin-bottom: 8px">
          <div>SN：{{ existingOem.sn0 || '-' }} / {{ existingOem.sn1 || '-' }}</div>
          <div>可直接「跳过烧录，直接测试」；如确需重烧，请勾选下方「允许重新烧录」。</div>
        </el-alert>
        <el-checkbox v-if="hasExistingSn" v-model="allowReburn" style="margin: 0 0 8px 4px">
          允许重新烧录（该设备已有 SN）
        </el-checkbox>
      </div>

      <!-- 号池：左 SN 右 MAC -->
      <div class="pool-row">
        <div class="pool-col">
          <div class="pool-head">
            <span class="pool-title">SN 池</span>
            <el-input v-model="snQuery" size="small" placeholder="搜索 SN" clearable style="width: 150px"
                      @keyup.enter="loadPool('sn')" @clear="loadPool('sn')" />
            <el-button size="small" @click="loadPool('sn')">刷新</el-button>
            <el-tag size="small" type="success">unused {{ snCounts.unused || 0 }}</el-tag>
          </div>
          <el-table :data="snItems" size="small" height="300" highlight-current-row
                    @current-change="(r:any)=>selectRow('sn', r)">
            <el-table-column label="SN0" min-width="170">
              <template #default="{ row }">{{ row.sn0 }}</template>
            </el-table-column>
            <el-table-column prop="sn1" label="SN1" min-width="170" />
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag size="small" :type="statusType(row.status)">{{ row.status }}</el-tag>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <div class="pool-col">
          <div class="pool-head">
            <span class="pool-title">MAC 池</span>
            <el-input v-model="macQuery" size="small" placeholder="搜索 MAC" clearable style="width: 150px"
                      @keyup.enter="loadPool('mac')" @clear="loadPool('mac')" />
            <el-button size="small" @click="loadPool('mac')">刷新</el-button>
            <el-tag size="small" type="success">unused {{ macCounts.unused || 0 }}</el-tag>
          </div>
          <el-table :data="macItems" size="small" height="300" highlight-current-row
                    @current-change="(r:any)=>selectRow('mac', r)">
            <el-table-column prop="mac0" label="MAC0" min-width="150" />
            <el-table-column prop="mac1" label="MAC1" min-width="150" />
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag size="small" :type="statusType(row.status)">{{ row.status }}</el-tag>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </div>

      <!-- 已选与操作 -->
      <div class="selected-line">
        <span>已选：</span>
        <span class="sel">SN0 {{ selectedSn?.sn0 || '-' }} / SN1 {{ selectedSn?.sn1 || '-' }}</span>
        <span class="sel">MAC0 {{ selectedMac?.mac0 || '-' }} / MAC1 {{ selectedMac?.mac1 || '-' }}</span>
      </div>

      <div class="actions">
        <el-button @click="clearSelection">清空选择</el-button>
        <el-button v-if="hasExistingSn" type="success" plain
                   :disabled="burning" @click="skipBurn">
          跳过烧录，直接测试
        </el-button>
        <el-button type="primary" :loading="burning"
                   :disabled="!canBurn" @click="burn">
          确认绑定并烧录
        </el-button>
      </div>

      <div v-if="result" class="result-box">
        <el-alert :title="result.success ? '烧录成功' : '烧录失败'"
                  :type="result.success ? 'success' : 'error'" :closable="false">
          <div class="result-msg">{{ result.message }}</div>
        </el-alert>
        <el-table :data="result.fields || []" size="small" style="margin-top: 8px">
          <el-table-column prop="field" label="字段" width="140" />
          <el-table-column label="结果" width="80">
            <template #default="{ row }">
              <el-tag size="small" :type="row.ok ? 'success' : 'danger'">{{ row.ok ? 'PASS' : 'FAIL' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="输出" min-width="300" show-overflow-tooltip>
            <template #default="{ row }">{{ row.tail }}</template>
          </el-table-column>
        </el-table>
      </div>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { ref, reactive, computed } from 'vue'
import { ElMessage } from 'element-plus'
import http from '@/api/http'

const props = defineProps<{
  modelValue: boolean
  deviceIp: string
  defaultProductType?: string
  defaultModuleType?: string
  defaultDtsType?: string
}>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void; (e: 'done', payload?: any): void }>()

const rules = ref<any>({})
const productTypes = computed<any[]>(() => rules.value.product_types || [])
const dtsGroups = computed<any>(() => rules.value.dts_groups || {})
const currentProduct = computed<any>(() =>
  productTypes.value.find(p => p.code === form.product_type) || {})
const line = computed(() => currentProduct.value.line || 'SE13')

const form = reactive({ product_type: '0x01', module_type: '', dts_type: '' })

const snItems = ref<any[]>([])
const macItems = ref<any[]>([])
const snCounts = ref<any>({})
const macCounts = ref<any>({})
const snQuery = ref('')
const macQuery = ref('')
const selectedSn = ref<any>(null)
const selectedMac = ref<any>(null)

const burning = ref(false)
const dtsLoading = ref(false)
const result = ref<any>(null)
const existingOem = ref<any>(null)
const allowReburn = ref(false)
const hasExistingSn = computed(() => !!(existingOem.value?.sn0 || existingOem.value?.sn1))

const canBurn = computed(() =>
  !!props.deviceIp && !!selectedSn.value && !!selectedMac.value &&
  !!form.module_type && !!form.dts_type && !burning.value &&
  (!hasExistingSn.value || allowReburn.value))

function statusType(s: string) {
  return s === 'unused' ? 'success' : s === 'reserved' ? 'warning' : 'info'
}

async function onOpen() {
  result.value = null
  existingOem.value = null
  allowReburn.value = false
  clearSelection()
  try {
    rules.value = await http.get('/oem/rules')
    if (props.defaultProductType) form.product_type = props.defaultProductType
    if (props.defaultDtsType) form.dts_type = props.defaultDtsType
    else if (!form.dts_type) form.dts_type = rules.value.default_dts || ''
    onProductTypeChange(form.product_type, false)
    if (props.defaultModuleType) form.module_type = props.defaultModuleType
  } catch (e) {}
  // 烧录前读取板上已有 SN，已有则默认拦截
  if (props.deviceIp) {
    try {
      existingOem.value = await http.get('/oem/device-info',
        { params: { device_ip: props.deviceIp }, silent: true } as any)
    } catch (e) {
      existingOem.value = null
    }
  }
  loadPool('sn')
  loadPool('mac')
}

function onProductTypeChange(code: string, clear = true) {
  const p = productTypes.value.find(x => x.code === code)
  if (p) form.module_type = p.module_type || ''
  if (clear) { /* 保持 DTS 选择 */ }
}

async function loadPool(kind: 'sn' | 'mac') {
  try {
    const q = kind === 'sn' ? snQuery.value : macQuery.value
    const res: any = await http.get(`/oem/pool/${kind}`, { params: { q, page_size: 100, line: line.value } })
    if (kind === 'sn') { snItems.value = res.items || []; snCounts.value = res.counts || {} }
    else { macItems.value = res.items || []; macCounts.value = res.counts || {} }
  } catch (e) {}
}

function selectRow(kind: 'sn' | 'mac', row: any) {
  if (!row) return
  if (row.status !== 'unused') {
    ElMessage.warning(`该 ${kind === 'sn' ? 'SN' : 'MAC'} 状态为 ${row.status}，不可选择`)
    return
  }
  if (kind === 'sn') selectedSn.value = row
  else selectedMac.value = row
}

function clearSelection() {
  selectedSn.value = null
  selectedMac.value = null
}

function skipBurn() {
  if (!existingOem.value) return
  emit('done', {
    skipped: true,
    sn0: existingOem.value.sn0 || '',
    sn1: existingOem.value.sn1 || '',
    mac0: existingOem.value.mac0 || '',
    mac1: existingOem.value.mac1 || '',
  })
  emit('update:modelValue', false)
}

async function switchDts() {
  if (!props.deviceIp) { ElMessage.warning('请先选择设备'); return }
  dtsLoading.value = true
  try {
    const res: any = await http.post('/oem/dts', { device_ip: props.deviceIp, dts_type: form.dts_type })
    if (res.success) ElMessage.success(`DTS 已切换为 ${form.dts_type}`)
    else ElMessage.error('DTS 切换失败: ' + (res.output || ''))
  } catch (e: any) {
    ElMessage.error('DTS 切换失败: ' + (e?.detail || e?.message || '未知错误'))
  } finally {
    dtsLoading.value = false
  }
}

async function burn() {
  if (!canBurn.value) return
  burning.value = true
  result.value = null
  let snToken = '', macToken = ''
  try {
    const r1: any = await http.post('/oem/reserve', { kind: 'sn', ids: [selectedSn.value.id] })
    snToken = r1.token
    const r2: any = await http.post('/oem/reserve', { kind: 'mac', ids: [selectedMac.value.id] })
    macToken = r2.token

    const res: any = await http.post('/oem/burn', {
      device_ip: props.deviceIp,
      sn_ids: [selectedSn.value.id],
      mac_ids: [selectedMac.value.id],
      product_type: form.product_type,
      module_type: form.module_type,
      dts_type: form.dts_type,
      force: allowReburn.value,
    }, { timeout: 300000 } as any)
    result.value = res
    if (res.success) {
      ElMessage.success('OEM 烧录成功，已写入绑定总表')
      selectedSn.value = null
      selectedMac.value = null
      emit('done', res)
    } else if (res.code === 'already_burned') {
      existingOem.value = { sn0: res.existing_sn || '', sn1: res.existing_sn1 || '' }
      allowReburn.value = false
      ElMessage.error(res.message || '该设备已烧录过 SN，请确认是否换板或允许重烧')
    } else {
      ElMessage.error('OEM 烧录失败: ' + (res.message || ''))
    }
    loadPool('sn'); loadPool('mac')
  } catch (e: any) {
    ElMessage.error('OEM 烧录失败: ' + (e?.detail || e?.message || '未知错误'))
    // 失败时释放占用
    try {
      if (selectedSn.value) await http.post('/oem/release', { kind: 'sn', ids: [selectedSn.value.id], token: snToken })
      if (selectedMac.value) await http.post('/oem/release', { kind: 'mac', ids: [selectedMac.value.id], token: macToken })
    } catch {}
    loadPool('sn'); loadPool('mac')
  } finally {
    burning.value = false
  }
}
</script>

<style scoped>
.oem-body { color: var(--text-primary); }
.oem-params { margin-bottom: 8px; }
.fixed-line { font-size: 12px; color: var(--text-secondary); margin: 2px 0 12px 4px; }
.fixed-line b { color: var(--text-primary); font-weight: 600; }
.pool-row { display: flex; gap: 16px; }
.pool-col { flex: 1; min-width: 0; }
.pool-head { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.pool-title { font-weight: 600; color: var(--text-primary); }
.selected-line {
  margin-top: 10px; display: flex; gap: 16px; flex-wrap: wrap;
  font-size: 13px; color: var(--text-secondary);
}
.selected-line .sel { color: var(--text-primary); font-family: var(--font-mono); }
.actions { margin-top: 10px; display: flex; justify-content: flex-end; gap: 8px; }
.result-box { margin-top: 12px; }
.result-msg { font-size: 13px; margin-top: 4px; }
</style>

<style>
.oem-dialog {
  --el-dialog-bg-color: var(--bg-card);
  background-color: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 8px;
}
.oem-dialog .el-dialog__header { border-bottom: 1px solid var(--border-color); margin-right: 0; }
.oem-dialog .el-dialog__title { color: var(--text-primary); font-weight: 600; }
.oem-dialog .el-dialog__body { max-height: 82vh; overflow-y: auto; }
</style>