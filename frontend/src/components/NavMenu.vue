<template>
  <el-menu
    :default-active="activeRoute"
    class="nav-menu"
    background-color="var(--bg-secondary)"
    text-color="var(--text-secondary)"
    active-text-color="var(--accent)"
    :router="true"
    :collapse="false"
  >
    <div class="logo">
      <el-dropdown trigger="click" @command="handleProductLineSwitch">
        <span class="logo-dropdown-trigger">
          {{ currentLineLabel }} <el-icon><ArrowDown /></el-icon>
        </span>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item
              v-for="line in productLines"
              :key="line.key"
              :command="line.key"
              :class="{ 'is-active': line.key === currentLine }"
            >
              {{ line.label }}
            </el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </div>
    <el-menu-item index="/idh">
      <el-icon><Tickets /></el-icon>
      <span>工单任务</span>
    </el-menu-item>
    <el-menu-item v-if="currentLine === 'SM13'" index="/interface-test">
      <el-icon><Promotion /></el-icon>
      <span>SM13 接口测试</span>
    </el-menu-item>
    <el-menu-item index="/cluster-aging">
      <el-icon><Connection /></el-icon>
      <span>老化测试</span>
    </el-menu-item>
    <el-menu-item v-if="currentLine !== 'SM13'" index="/interface-test">
      <el-icon><Cpu /></el-icon>
      <span>接口测试</span>
    </el-menu-item>
    <el-menu-item index="/results">
      <el-icon><Document /></el-icon>
      <span>测试结果</span>
    </el-menu-item>
    <el-menu-item index="/oem">
      <el-icon><Files /></el-icon>
      <span>OEM 数据</span>
    </el-menu-item>
    <el-menu-item index="/sn-captures">
      <el-icon><Picture /></el-icon>
      <span>外观检测</span>
    </el-menu-item>
    <el-menu-item index="/camera-preview">
      <el-icon><VideoCamera /></el-icon>
      <span>调机预览</span>
    </el-menu-item>
    <el-menu-item index="/config">
      <el-icon><Setting /></el-icon>
      <span>配置管理</span>
    </el-menu-item>
    <el-menu-item index="/firmware">
      <el-icon><Box /></el-icon>
      <span>固件版本</span>
    </el-menu-item>
  </el-menu>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Document, Setting, Connection, Cpu, Picture, VideoCamera, ArrowDown, Files, Tickets, Promotion, Box } from '@element-plus/icons-vue'
import { useProductLine } from '@/stores/productLine'

const route = useRoute()
const router = useRouter()
const activeRoute = computed(() => {
  const path = route.path
  if (path.startsWith('/test-config') || path.startsWith('/test-run')) return '/cluster-aging'
  return path
})

const { current, config, switchTo } = useProductLine()

const currentLine = computed(() => current.value)
const currentLineLabel = computed(() => config.value.label)

const productLines = [
  { key: 'Athena2' as const, label: 'Athena2 产测' },
  { key: 'X2' as const, label: 'SE13 产测' },
  { key: 'SM13' as const, label: 'SM13 产测' },
]

function handleProductLineSwitch(line: string) {
  switchTo(line as 'Athena2' | 'X2' | 'SM13')
  // SM13 主入口 = /interface-test（接口循环/产测码）。/production（产测循环）
  // 只是高级入口，不进 SM13 导航；切到其它线时若停在 /production 则退回接口测试。
  if (line !== 'SM13' && route.path === '/production') {
    router.push('/interface-test')
  }
}
</script>

<style scoped>
.nav-menu {
  width: 200px;
  min-height: 100vh;
  border-right: 1px solid var(--border-color);
}
.logo {
  height: 56px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-bottom: 1px solid var(--border-color);
}
.logo-dropdown-trigger {
  font-size: 18px;
  font-weight: bold;
  color: var(--accent);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  user-select: none;
}
.logo-dropdown-trigger:hover {
  opacity: 0.8;
}
.is-active {
  color: var(--accent);
  font-weight: bold;
}
</style>