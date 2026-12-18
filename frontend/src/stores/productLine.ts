import { ref, computed } from "vue"

export type ProductLine = "Athena2" | "X2" | "SM13"

interface ProductLineConfig {
  key: ProductLine
  label: string
  testTypes: string[]
  profiles: string[]
  agingTestType: string
}

const ATHENA2_CONFIG: ProductLineConfig = {
  key: "Athena2",
  label: "Athena2 产测",
  testTypes: ["se9_interface_test", "evb_interface_test"],
  profiles: ["SE9通用接口测试", "BM1688 EVB 通用接口测试", "SE9-16-BP1-18"],
  agingTestType: "se9_aging_test",
}

const X2_CONFIG: ProductLineConfig = {
  key: "X2",
  label: "SE13 产测",
  testTypes: ["se13_interface_test"],
  profiles: ["SE13 S64-A0-A3-10"],
  agingTestType: "se13_aging_test",
}

const SM13_CONFIG: ProductLineConfig = {
  key: "SM13",
  label: "SM13 产测",
  testTypes: ["sm13_interface_test"],
  profiles: ["SM13(S64-N3-83-10)"],
  agingTestType: "sm13_aging_test",
}

// 按 key 查表，避免三元表达式在新增产品线时静默回落到 Athena2
const LINE_CONFIGS: Record<ProductLine, ProductLineConfig> = {
  Athena2: ATHENA2_CONFIG,
  X2: X2_CONFIG,
  SM13: SM13_CONFIG,
}

const current = ref<ProductLine>(loadProductLine())

function loadProductLine(): ProductLine {
  try {
    const saved = localStorage.getItem("productLine")
    if (saved === "X2" || saved === "SM13") return saved
  } catch {}
  return "Athena2"
}

function switchTo(line: ProductLine) {
  current.value = line
  try { localStorage.setItem("productLine", line) } catch {}
}

const config = computed<ProductLineConfig>(() => LINE_CONFIGS[current.value] || ATHENA2_CONFIG)

const defaultTestType = computed(() => config.value.testTypes[0])

export function useProductLine() {
  return { current, config, defaultTestType, switchTo }
}
