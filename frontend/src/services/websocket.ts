import { ref } from 'vue'

export interface WSMessage {
  type: string
  data: Record<string, any>
  // 单调递增序号：数组会裁剪旧消息，消费方必须按 seq 而不是数组下标处理
  seq: number
}

const MAX_MESSAGES = 500
const RECONNECT_MIN_MS = 1000
const RECONNECT_MAX_MS = 15000

export function useWebSocket(testId: string) {
  const ws = ref<WebSocket | null>(null)
  const connected = ref(false)
  const messages = ref<WSMessage[]>([])
  let seqCounter = 0
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null
  let reconnectDelay = RECONNECT_MIN_MS
  let closedByUser = false

  const scheduleReconnect = () => {
    if (closedByUser || reconnectTimer) return
    const delay = reconnectDelay
    reconnectDelay = Math.min(RECONNECT_MAX_MS, reconnectDelay * 2)
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null
      connect()
    }, delay)
  }

  const connect = () => {
    if (closedByUser) return
    if (ws.value && (ws.value.readyState === WebSocket.OPEN ||
                     ws.value.readyState === WebSocket.CONNECTING)) {
      return
    }
    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    const url = `${protocol}//${location.host}/ws/v1/tests/${testId}`

    const sock = new WebSocket(url)
    ws.value = sock

    sock.onopen = () => {
      connected.value = true
      reconnectDelay = RECONNECT_MIN_MS
      sock.send(JSON.stringify({
        type: 'subscribe',
        topics: ['log', 'progress', 'interaction', 'status'],
      }))
    }

    sock.onmessage = (event) => {
      let msg: any
      try {
        msg = JSON.parse(event.data)
      } catch {
        return
      }
      const item: WSMessage = { ...msg, seq: ++seqCounter }
      // 整体替换数组，避免大数组深 watch；旧消息可以安全丢弃，seq 不回收
      const next = messages.value.length >= MAX_MESSAGES
        ? messages.value.slice(messages.value.length - MAX_MESSAGES + 1)
        : messages.value.slice()
      next.push(item)
      messages.value = next
    }

    sock.onclose = () => {
      connected.value = false
      if (ws.value === sock) ws.value = null
      scheduleReconnect()
    }

    sock.onerror = () => {
      connected.value = false
      try { sock.close() } catch {}
    }
  }

  const disconnect = () => {
    closedByUser = true
    if (reconnectTimer) {
      clearTimeout(reconnectTimer)
      reconnectTimer = null
    }
    ws.value?.close()
    ws.value = null
    connected.value = false
  }

  const send = (type: string, data: Record<string, any> = {}) => {
    if (ws.value?.readyState !== WebSocket.OPEN) return false
    ws.value.send(JSON.stringify({ type, ...data }))
    return true
  }

  return { ws, connected, messages, connect, disconnect, send }
}
