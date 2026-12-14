class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super()
    if (sampleRate !== 16000) throw new Error('PCM capture expects a 16 kHz audio context')
    this.frame = new ArrayBuffer(640)
    this.samples = new DataView(this.frame)
    this.position = 0
    this.enabled = false
    this.epoch = 0
    this.port.onmessage = ({ data }) => {
      this.position = 0
      this.enabled = data.enabled
      this.epoch = data.epoch
    }
  }

  process(inputs) {
    const channel = inputs[0]?.[0]
    if (!channel || !this.enabled) return true
    for (const value of channel) {
      const limited = Math.max(-1, Math.min(1, value))
      this.samples.setInt16(this.position * 2, limited * (limited < 0 ? 32768 : 32767), true)
      if (++this.position === 320) {
        this.port.postMessage({ pcm: this.frame, epoch: this.epoch }, [this.frame])
        this.frame = new ArrayBuffer(640)
        this.samples = new DataView(this.frame)
        this.position = 0
      }
    }
    return true
  }
}

registerProcessor('pcm-capture', PcmCapture)
