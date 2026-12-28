import { measureRegion } from './geometry'

self.onmessage = ({data}) => {
  const {pixels, width, height, region, anchor, gray} = data
  self.postMessage(measureRegion(pixels, width, height, region, anchor, gray, data.multi, data.spacing))
}
