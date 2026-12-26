import type { MetadataRoute } from 'next';

// Installable on a phone. The icons are the Kisa clover on the app background;
// sources are public/icons/*.svg, and scripts/render-icons.mjs draws the PNGs.
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: 'Fortitude',
    short_name: 'Fortitude',
    description: 'Practise trading with virtual rupees.',
    start_url: '/home',
    display: 'standalone',
    background_color: '#f7f5f0',
    theme_color: '#f7f5f0',
    icons: [
      { src: '/icons/icon-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
      { src: '/icons/icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
      {
        src: '/icons/icon-maskable-512.png',
        sizes: '512x512',
        type: 'image/png',
        purpose: 'maskable',
      },
      { src: '/icons/icon.svg', sizes: 'any', type: 'image/svg+xml', purpose: 'any' },
    ],
  };
}
