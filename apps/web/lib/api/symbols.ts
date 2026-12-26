/**
 * The web app's instrument ids, and the symbols the api knows them by.
 *
 * The api's catalogue is the source (`instruments.symbol`); this is only the
 * translation, so a screen can keep saying "gold" in its URLs. An id missing
 * from here is not an instrument, and callers treat it as unknown.
 */
export const API_SYMBOL: Readonly<Record<string, string>> = {
  gold: 'XAUTUSD',
  silver: 'SLVONUSD',
  crude: 'OILUSD',
  qqqx: 'QQQBUSD',
  spyx: 'SPYBUSD',
  nvdax: 'NVDABUSD',
  tslax: 'TSLABUSD',
  aaplx: 'AAPLBUSD',
};
