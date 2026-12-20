import { measureRegion } from './geometry'

self.onmessage = ({data}) => {
  const {pixels, width, height, region, anchor} = data
  self.postMessage(measureRegion(pixels, width, height, region, anchor))
}
