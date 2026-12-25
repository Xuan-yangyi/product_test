<template>
  <el-dialog
    :model-value="modelValue"
    :title="`OEM 烧录（${line}）`"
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
          <el-form-item v-if="line === 'SE13'" label="产测码">
            <el-input v-model="form.test_code" maxlength="8"
                      @input="form.test_code = (form.test_code || '').toUpperCase()"
                      placeholder="身份回传用，可留空" style="width: 190px" />
          </el-form-item>
          <el-form-item>
            <el-button @click="switchDts" :loading="dtsLoading" :disabled="!deviceIp || !form.dts_type">
              仅切换 DTS
            </el-button>
          </el-form-item>
        </el-form>
        <el-alert v-if="line === 'SE13'" type="info" :closable="false" show-icon
                  title="SE13 只写 Device SN 和产品信息，不写 SN/MAC0/MAC1；必须保留板端出厂 MAC0"
                  style="margin-bottom: 8px" />
        <el-alert v-if="line === 'SE13' && !boardMacValid" type="error" :closable="false" show-icon
                  title="SE13 板端 MAC0 为空或全零，不能烧录"
                  style="margin-bottom: 8px">
          <div>
            当前 MAC0：{{ existingOem?.mac0 || '未读到' }}。
            本流程不写 MAC，请先修复/恢复出厂 MAC 后再烧录。
          </div>
        </el-alert>
        <div class="fixed-line">
          固定值：VENDER <b>{{ rules.fixed?.vender || 'SOPHGO' }}</b> ·
          HW_VERSION <b>{{ currentProduct?.hw_version || 'V1.0' }}</b> ·
          PRODUCT <b>{{ currentProduct?.product || 'SE13' }}</b> ·
          CHIP <b>{{ currentProduct?.chip || 'CV84X6' }}</b>
        </div>
        <el-alert v-if="hasExistingSn" type="warning" :closable="false" show-icon
                  title="该设备已烧录过 SN" style="margin-bottom: 8px">
          <div>SN：{{ existingOem.sn0 || '-' }} / {{ existingOem.sn1 || '-' }}</div>
          <div v-if="canSkipBurn" style="margin-top: 4px; color: #67c23a;">
            该 SN 已在当前号池绑定（{{ existingBound.burned_at || '' }}），复测可直接「跳过烧录，仅做接口测试」。
          </div>
          <div v-else-if="hasExistingSn" style="margin-top: 4px; color: #e6a23c;">
            号池中未找到该 SN 的绑定记录，仍可「跳过烧录，仅做接口测试」——但测试结果不会关联批次与 IDH 回填。
          </div>
          <div v-else>号池中未找到该 SN 的绑定记录；如需复测请先确认号池，或勾选下方「允许重新烧录」。</div>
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
            <el-select v-model="snStatus" size="small" style="width: 100px" @change="loadPool('sn')">
              <el-option label="未使用" value="unused" />
              <el-option label="已预留" value="reserved" />
              <el-option label="已使用" value="used" />
              <el-option label="全部" value="" />
            </el-select>
            <el-select v-model="snBatch" size="small" style="width: 190px" @change="loadPool('sn')"
                       placeholder="批次">
              <el-option label="全部批次" value="" />
              <el-option v-for="b in snBatches" :key="b.batch"
                         :label="batchLabel(b)" :value="b.batch" />
            </el-select>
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
            <el-table-column label="批次" width="150" show-overflow-tooltip>
              <template #default="{ row }">
                <el-tag v-if="isIdhBatch(row.batch)" size="small" type="warning">{{ row.batch }}</el-tag>
                <span v-else class="text-muted">{{ row.batch || '-' }}</span>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <div class="pool-col">
          <div class="pool-head">
            <span class="pool-title">MAC 池</span>
            <el-select v-model="macStatus" size="small" style="width: 100px" @change="loadPool('mac')">
              <el-option label="未使用" value="unused" />
              <el-option label="已预留" value="reserved" />
              <el-option label="已使用" value="used" />
              <el-option label="全部" value="" />
            </el-select>
            <el-select v-model="macBatch" size="small" style="width: 190px" @change="loadPool('mac')"
                       placeholder="批次">
              <el-option label="全部批次" value="" />
              <el-option v-for="b in macBatches" :key="b.batch"
                         :label="batchLabel(b)" :value="b.batch" />
            </el-select>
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
            <el-table-column label="批次" width="150" show-overflow-tooltip>
              <template #default="{ row }">
                <el-tag v-if="isIdhBatch(row.batch)" size="small" type="warning">{{ row.batch }}</el-tag>
                <span v-else class="text-muted">{{ row.batch || '-' }}</span>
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
        <template v-if="props.mode === 'select'">
          <el-button type="primary" :disabled="!selectedSn || !selectedMac" @click="confirmSelect">
            确定选择
          </el-button>
        </template>
        <template v-else>
          <el-button v-if="canSkipBurn" type="success" plain @click="skipBurn">
            跳过烧录，仅做接口测试
          </el-button>
          <el-button type="primary" :loading="burning"
                     :disabled="!canBurn" @click="burn">
            确认绑定并烧录
          </el-button>
        </template>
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
import { ElMessage, ElMessageBox } from 'element-plus'
import http from '@/api/http'

const props = defineProps<{
  modelValue: boolean
  deviceIp: string
  defaultProductType?: string
  defaultModuleType?: string
  defaultDtsType?: string
  // select：只从号池选 SN/MAC 返回给调用方，不执行烧录（生产测试页用）
  mode?: 'burn' | 'select'
}>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void;
  (e: 'done', payload?: any): void; (e: 'select', payload: any): void }>()

const rules = ref<any>({})
const productTypes = computed<any[]>(() => rules.value.product_types || [])
const dtsGroups = computed<any>(() => rules.value.dts_groups || {})
const currentProduct = computed<any>(() =>
  productTypes.value.find(p => p.code === form.product_type) || {})
const line = computed(() => currentProduct.value.line || 'SE13')

const form = reactive({ product_type: '0x01', module_type: '', dts_type: '', test_code: '' })

const snItems = ref<any[]>([])
const macItems = ref<any[]>([])
const snCounts = ref<any>({})
const macCounts = ref<any>({})
const snQuery = ref('')
const macQuery = ref('')
// 默认只看未使用：号池按 id 倒序，已用记录会排在最前，容易被误认为“选不了”
const snStatus = ref('unused')
const macStatus = ref('unused')
// 批次筛选：生产时选 IDH-工单号 批次，调试用本地批次（LOCAL-*/B*/DIR-*）
const snBatch = ref('')
const macBatch = ref('')
const snBatches = ref<any[]>([])
const macBatches = ref<any[]>([])
const isIdhBatch = (b: string) => !!b && b.startsWith('IDH-')
const batchLabel = (b: any) => `${b.batch || '未命名'}（未使用 ${b.unused ?? 0}）`
const selectedSn = ref<any>(null)
const selectedMac = ref<any>(null)

const burning = ref(false)
const dtsLoading = ref(false)
const result = ref<any>(null)
const existingOem = ref<any>(null)
const allowReburn = ref(false)
const hasExistingSn = computed(() => !!(existingOem.value?.sn0 || existingOem.value?.sn1))
// SE13 不写 MAC，必须保留板端出厂 MAC；空/全零视为异常板，不允许烧录
const boardMac0 = computed(() => String(existingOem.value?.mac0 || '').trim().toLowerCase())
const boardMacValid = computed(() =>
  /^[0-9a-f]{12}$/.test(boardMac0.value) && boardMac0.value !== '000000000000')
// 板上已有 SN 就允许跳过烧录；能在号池绑定记录里查到则额外给绿色提示（结果可关联批次/IDH）
const existingBound = ref<any>(null)
const canSkipBurn = computed(() => hasExistingSn.value)

async function checkExistingBinding() {
  existingBound.value = null
  const sn0 = (existingOem.value?.sn0 || '').trim()
  const sn1 = (existingOem.value?.sn1 || '').trim()
  const q = sn0 || sn1
  if (!q) return
  try {
    const res: any = await http.get('/oem/bindings',
      { params: { q, line: line.value, page_size: 5 }, silent: true } as any)
    const hit = (res.items || []).find((b: any) => {
      const b0 = (b.sn0 || '').trim()
      const b1 = (b.sn1 || '').trim()
      // SE13 只有 DEVICE_SN（sn1），不能再用空 sn0 去匹配
      const matched = sn0 ? b0 === sn0 : (!!sn1 && b1 === sn1)
      return matched && (b.result || '') !== 'fail'
    })
    if (hit) existingBound.value = hit
  } catch (e) {
    existingBound.value = null
  }
}

// 跳过烧录：把板上已有 SN/MAC 作为本台结果返回给上层，继续接口测试
async function skipBurn() {
  const b = existingBound.value
  if (!b) {
    // 号池查不到绑定时仍允许跳过（复测/返修板常见），但要明确代价
    try {
      await ElMessageBox.confirm(
        `该板已有 SN/DEVICE_SN（${existingOem.value?.sn0 || existingOem.value?.sn1 || '-'}）` +
        '但未在号池找到绑定记录。跳过烧录后接口测试照常进行，' +
        '但结果不会关联批次与 IDH 回填。确定继续？',
        '跳过烧录', { type: 'warning', confirmButtonText: '跳过烧录', cancelButtonText: '取消' })
    } catch { return }
  }
  const sn0 = (b?.sn0 || existingOem.value?.sn0 || '').trim()
  const sn1 = (b?.sn1 || existingOem.value?.sn1 || '').trim()
  const mac0 = (b?.mac0 || existingOem.value?.mac0 || '').trim()
  const mac1 = (b?.mac1 || existingOem.value?.mac1 || mac0).trim()
  if (!sn0 && !sn1) {
    ElMessage.error('没有读到板上的 SN/DEVICE_SN，无法跳过烧录')
    return
  }
  if (line.value === 'SE13' && !boardMacValid.value) {
    ElMessage.error(`SE13 板端 MAC0 无效（${existingOem.value?.mac0 || '未读到'}），不能跳过烧录`)
    return
  }
  emit('done', {
    skipped: true,
    success: true,
    device_ip: props.deviceIp,
    sn0, sn1, mac0, mac1,
    bound: !!b,
    message: b ? '已跳过烧录（该 SN 已在号池绑定）' : '已跳过烧录（号池无绑定记录）',
  })
  emit('update:modelValue', false)
}

const canBurn = computed(() =>
  !!props.deviceIp && !!selectedSn.value &&
  (line.value === 'SE13' ? boardMacValid.value : !!selectedMac.value) &&
  !!form.module_type && !!form.dts_type && !burning.value &&
  (!hasExistingSn.value || allowReburn.value))

function statusType(s: string) {
  return s === 'unused' ? 'success' : s === 'reserved' ? 'warning' : 'info'
}

async function onOpen() {
  result.value = null
  existingOem.value = null
  allowReburn.value = false
  existingBound.value = null
  clearSelection()
  // 每次打开都重置批次筛选，避免沿用上一块板/上一条产品线的批次导致号池为空
  snBatch.value = ''
  macBatch.value = ''
  try {
    rules.value = await http.get('/oem/rules')
    if (props.defaultProductType) form.product_type = props.defaultProductType
    if (props.defaultDtsType) form.dts_type = props.defaultDtsType
    else if (!form.dts_type) form.dts_type = rules.value.default_dts || ''
    onProductTypeChange(form.product_type, false)
    if (props.defaultModuleType) form.module_type = props.defaultModuleType
  } catch (e) {}
  // 烧录前读取板上已有 SN，已有则默认拦截；仅选号模式不读设备（板子可能还在 u-boot）
  if (props.deviceIp && props.mode !== 'select') {
    try {
      existingOem.value = await http.get('/oem/device-info',
        { params: { device_ip: props.deviceIp }, silent: true } as any)
    } catch (e) {
      existingOem.value = null
    }
  }
  await checkExistingBinding()
  loadPool('sn')
  loadPool('mac')
}

function confirmSelect() {
  if (!selectedSn.value || !selectedMac.value) return
  emit('select', {
    sn: selectedSn.value, mac: selectedMac.value,
    product_type: form.product_type, module_type: form.module_type, dts_type: form.dts_type,
  })
  emit('update:modelValue', false)
}

function onProductTypeChange(code: string, clear = true) {
  const p = productTypes.value.find(x => x.code === code)
  if (p) form.module_type = p.module_type || ''
  if (clear) { /* 保持 DTS 选择 */ }
}

async function loadPool(kind: 'sn' | 'mac') {
  try {
    const q = kind === 'sn' ? snQuery.value : macQuery.value
    const status = kind === 'sn' ? snStatus.value : macStatus.value
    const batch = kind === 'sn' ? snBatch.value : macBatch.value
    const res: any = await http.get(`/oem/pool/${kind}`, { params: { q, status, batch, page_size: 200, line: line.value } })
    if (kind === 'sn') {
      snItems.value = res.items || []
      snCounts.value = res.counts || {}
      snBatches.value = res.batches || []
    } else {
      macItems.value = res.items || []
      macCounts.value = res.counts || {}
      macBatches.value = res.batches || []
    }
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
    let macToken = ''
    if (selectedMac.value) {
      const r2: any = await http.post('/oem/reserve', { kind: 'mac', ids: [selectedMac.value.id] })
      macToken = r2.token
    }

    const res: any = await http.post('/oem/burn', {
      device_ip: props.deviceIp,
      sn_ids: [selectedSn.value.id],
      mac_ids: selectedMac.value ? [selectedMac.value.id] : [],
      product_type: form.product_type,
      module_type: form.module_type,
      dts_type: form.dts_type,
      test_code: form.test_code || '',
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