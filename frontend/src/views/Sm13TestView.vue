<template>
  <div class="sm13-test-view">
    <div class="sm13-head">
      <div>
        <h2>{{ pageTitle }}</h2>
        <div class="sm13-hint">{{ pageHint }}</div>
      </div>
      <el-button size="small" @click="toggleManual">
        {{ manualOpen ? '收起手动接口测试' : '展开手动接口测试（不刷机）' }}
      </el-button>
    </div>

    <!-- 主区：产测循环（刷机 + OEM + 接口测试 + 回填，多工位 TFTP 进展） -->
    <ProductionTestView />

    <!-- 同页下半部分：手动接口测试（不刷机），不再弹窗/跳转 -->
    <div v-if="manualOpen" class="manual-section">
      <div class="manual-head">
        <b>手动接口测试（不刷机）</b>
        <span class="manual-hint">已刷机单板复测用；产测循环请用上方「工位循环任务」</span>
      </div>
      <InterfaceTestView />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import ProductionTestView from '@/views/ProductionTestView.vue'
import InterfaceTestView from '@/views/InterfaceTestView.vue'
import { useProductLine } from '@/stores/productLine'

// 同一页面服务两条产品线：SM13 是“接口测试”合并页（TFTP 刷机 + 接口测试），
// SE13 从工单任务选「生产测试」跳到这里时显示生产测试标题，避免误导。
const { current } = useProductLine()
const isSM13 = computed(() => current.value === 'SM13')
const pageTitle = computed(() => (isSM13.value ? 'SM13 接口测试' : '生产测试'))
const pageHint = computed(() => (isSM13.value
  ? '一个页面完成全部 SM13 产测：工位上电 → U-Boot 自动 TFTP 刷机 → 烧录 OEM → 接口测试 → 回填结果；'
    + '多工位同时上电时，各工位的 TFTP 升级进展分别显示。'
    + '已刷机单板复测直接展开下方「手动接口测试（不刷机）」区域。'
  : 'SE13 生产测试（按工位循环）：烧录 OEM/DEVICE_SN、执行整机生产流程并回填结果；'
    + '日常接口产测请使用「接口测试」页的接口循环任务。'))

// 同页折叠：首次展开才挂载 InterfaceTestView，避免进入产测页就发扫描/轮询请求。
const manualOpen = ref(false)

function toggleManual() {
  manualOpen.value = !manualOpen.value
}
</script>

<style scoped>
.sm13-test-view {
  padding: 16px;
}
.sm13-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}
.sm13-head h2 {
  margin: 0;
  font-size: 20px;
}
.sm13-hint {
  margin-top: 2px;
  color: var(--text-secondary);
  font-size: 12px;
}
.manual-section {
  margin-top: 16px;
  border-top: 1px solid var(--border-color);
  padding-top: 12px;
}
.manual-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
  font-size: 14px;
}
.manual-hint {
  font-size: 12px;
  color: var(--text-secondary);
}
/* 子页面原本是独立路由，嵌入后去掉重复页头与 padding */
:deep(.production-view) {
  padding: 0;
}
:deep(.production-view > .page-header) {
  display: none;
}
:deep(.cluster-view) {
  padding: 0;
}
:deep(.cluster-view > .page-head) {
  display: none;
}
</style>
