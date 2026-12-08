class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super()
    this.frame = new ArrayBuffer(640)
    this.samples = new DataView(this.frame)
    this.position = 0
    this.port.onmessage = () => { this.position = 0 }
  }

  process(inputs) {
    const channel = inputs[0]?.[0]
    if (!channel) return true
    for (const value of channel) {
      const limited = Math.max(-1, Math.min(1, value))
      this.samples.setInt16(this.position * 2, limited * (limited < 0 ? 32768 : 32767), true)
      if (++this.position === 320) {
        this.port.postMessage(this.frame, [this.frame])
        this.frame = new ArrayBuffer(640)
        this.samples = new DataView(this.frame)
        this.position = 0
      }
    }
    return true
  }
}

registerProcessor('pcm-capture', PcmCapture)
