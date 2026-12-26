<template>
  <el-tag :type="tagType" :effect="effect" size="small">
    {{ label }}
  </el-tag>
</template>

<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(defineProps<{
  result: string
  skipped?: number
  effect?: 'dark' | 'light' | 'plain'
}>(), {
  effect: 'dark',
  skipped: 0,
})

const tagType = computed(() => {
  switch (props.result) {
    case 'pass': case 'completed': return 'success'
    case 'fail': case 'failed': return 'danger'
    case 'running': return 'warning'
    case 'pending': return 'info'
    case 'skip': return 'info'
    case 'stopped': return 'info'
    case 'interrupted': return 'warning'
    default: return 'info'
  }
})

const label = computed(() => {
  switch (props.result) {
    case 'pass': case 'completed':
      // 有跳过项时不能显示成纯 PASS，必须让“未验证”可见
      return props.skipped > 0 ? `PASS（含跳过 ${props.skipped} 项）` : 'PASS'
    case 'fail': case 'failed': return 'FAIL'
    case 'running': return 'RUN'
    case 'pending': return 'WAIT'
    case 'skip': return 'SKIP'
    case 'stopped': return 'STOP'
    case 'interrupted': return '中断'
    default: return props.result.toUpperCase()
  }
})
</script>
