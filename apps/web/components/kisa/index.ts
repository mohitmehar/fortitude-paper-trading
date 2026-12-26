/**
 * Kisa, the companion. Fortitude is the app; Kisa explains it.
 *
 * - `KisaFace`            the clover face (decoration unless given a `label`)
 * - `KisaProvider`        mounted once in the signed-in layout; draws the orb
 * - `useKisa()`           say / point / dock / quiet / tour
 * - `useFirstVisitTour()` a screen's tour, once per browser, re-runnable
 * - `ShowMeAround`        the chip that re-runs it
 * - `ScreenTour`          both in one line, usable from a server page:
 *                           <ScreenTour id="news" steps={[{ el: tourTarget('feed'), text: '…' }]} />
 *                         with `data-tour="feed"` on the element it points at
 *
 * Tours run once per browser per screen (`kisa-tour-<id>` in localStorage),
 * never under browser automation, and skip any step whose element is absent.
 *
 * Every word Kisa says is passed in by a screen. She points and explains; she
 * never places, changes or approves anything.
 */
export { KisaFace, type KisaFaceProps, type KisaMood } from './face';
export { KisaAnswerView, KisaChat, type KisaChatProps } from './kisa-chat';
export {
  KisaProvider,
  useKisa,
  type KisaApi,
  type KisaPointOptions,
  type KisaProviderProps,
  type KisaSayOptions,
  type KisaTarget,
  type KisaTourStep,
} from './kisa-provider';
export { tourTarget } from './targets';
export {
  ScreenTour,
  ShowMeAround,
  tourStorageKey,
  useFirstVisitTour,
  type FirstVisitTourOptions,
  type ScreenTourProps,
  type ScreenTourStep,
  type ShowMeAroundProps,
} from './tour';
