import { ref } from 'vue'

export interface WSMessage {
  type: string
  data: Record<string, any>
}

export function useWebSocket(testId: string, receive: (message: WSMessage) => void) {
  const connected = ref(false)
  let socket: WebSocket | null = null
  let retry: number | undefined
  let failures = 0

  function connect() {
    if (socket) return
    window.clearTimeout(retry)
    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    const current = new WebSocket(`${protocol}//${location.host}/ws/v1/tests/${testId}`)
    socket = current
    current.onopen = () => {
      if (socket !== current) return
      failures = 0
      connected.value = true
      current.send(JSON.stringify({
        type: 'subscribe',
        topics: ['log', 'progress', 'interaction', 'status'],
      }))
    }
    current.onmessage = event => {
      if (socket !== current) return
      let message: WSMessage
      try {
        message = JSON.parse(event.data)
      } catch {
        return
      }
      if (message?.type === 'subscribed' || message?.data) receive(message)
    }
    current.onclose = () => {
      if (socket !== current) return
      socket = null
      connected.value = false
      if (failures < 4) retry = window.setTimeout(connect, 1000 * 2 ** failures++)
    }
  }

  function disconnect() {
    window.clearTimeout(retry)
    const current = socket
    socket = null
    connected.value = false
    current?.close()
  }

  return { connected, connect, disconnect }
}
