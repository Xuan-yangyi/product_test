/** One WHEP session per camera, including the initial delay and any retries. */
export type CameraName = 'front' | 'back' | 'screen'

function waitForIce(pc: RTCPeerConnection, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const finish = () => {
      if (!signal.aborted && pc.iceGatheringState !== 'complete') return
      pc.removeEventListener('icegatheringstatechange', finish)
      signal.removeEventListener('abort', finish)
      if (signal.aborted) reject(new Error('Connection cancelled'))
      else resolve()
    }
    pc.addEventListener('icegatheringstatechange', finish)
    signal.addEventListener('abort', finish)
    finish()
  })
}

export function openCamera(
  name: CameraName,
  video: HTMLVideoElement,
  onState: (state: 'connecting' | 'online' | 'offline') => void,
): () => void {
  let attempts = 0
  let timer: number | undefined
  let dispose: (() => void) | undefined

  async function connect() {
    onState('connecting')
    const controller = new AbortController()
    const signal = controller.signal
    let peer: RTCPeerConnection | undefined

    function close() {
      window.clearTimeout(timer)
      controller.abort()
      if (peer) {
        peer.oniceconnectionstatechange = null
        peer.ontrack = null
        peer.close()
      }
      video.srcObject = null
    }

    function fail() {
      if (signal.aborted) return
      close()
      if (++attempts >= 3) onState('offline')
      else timer = window.setTimeout(connect, 3000)
    }

    dispose = close
    // A remote description can dispatch track before ICE is connected.
    timer = window.setTimeout(fail, 15000)
    try {
      const pc = new RTCPeerConnection({ iceServers: [] })
      peer = pc
      pc.addTransceiver('video', { direction: 'recvonly' })
      let hasTrack = false
      function updateState() {
        if (signal.aborted || !hasTrack) return
        if (pc.iceConnectionState !== 'connected' && pc.iceConnectionState !== 'completed') return
        window.clearTimeout(timer)
        attempts = 0
        onState('online')
      }
      pc.oniceconnectionstatechange = () => {
        if (pc.iceConnectionState === 'failed' || pc.iceConnectionState === 'disconnected') return fail()
        updateState()
      }
      pc.ontrack = (event) => {
        if (signal.aborted) return
        hasTrack = true
        video.srcObject = event.streams[0] ?? new MediaStream([event.track])
        updateState()
      }
      await pc.setLocalDescription(await pc.createOffer())
      await waitForIce(pc, signal)
      if (!pc.localDescription || signal.aborted) return
      const response = await fetch('/api/v1/camera/webrtc/whep/cam_' + name, {
        method: 'POST', headers: { 'Content-Type': 'application/sdp' },
        body: pc.localDescription.sdp, signal,
      })
      if (!response.ok) throw new Error('WHEP ' + response.status)
      const sdp = await response.text()
      if (!signal.aborted) await pc.setRemoteDescription({ type: 'answer', sdp })
    } catch {
      fail()
    }
  }

  timer = window.setTimeout(connect, name === 'front' ? 1000 : 2000)
  return () => {
    window.clearTimeout(timer)
    dispose?.()
  }
}
