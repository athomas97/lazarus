
import { createTheme, defaultVariantColorsResolver } from '@mantine/core'

export const THEME_KEY = 'lazarus-appearance'

export const APPEARANCES = {
  vaultdrive: { label: 'VaultDrive', scheme: 'dark', accent: '#F5D247', hover: '#FFE176', ink: '#17140B' },
  graphite: { label: 'Graphite', scheme: 'dark', accent: '#5EEAD4', hover: '#89F8E8', ink: '#0B2422' },
  daylight: { label: 'Daylight', scheme: 'light', accent: '#155E75', hover: '#104B60', ink: '#FFFFFF' },
}

export function savedAppearance() {
  try {
    const value = localStorage.getItem(THEME_KEY)
    return Object.hasOwn(APPEARANCES, value) ? value : 'vaultdrive'
  } catch {
    return 'vaultdrive'
  }
}

export function consoleTheme(appearance) {
  const { accent, hover, ink } = APPEARANCES[appearance]
  return createTheme({
    fontFamily: 'Inter, system-ui, sans-serif',
    headings: { fontFamily: '"Space Grotesk", Inter, system-ui, sans-serif', fontWeight: '700' },
    fontSizes: { xs: '0.875rem', sm: '0.875rem', md: '1rem', lg: '1.125rem', xl: '1.25rem' },
    primaryColor: 'brand',
    defaultRadius: 'md',
    colors: { brand: Array(10).fill(accent) },
    variantColorResolver: (input) => {
      const defaults = defaultVariantColorsResolver(input)
      if ((input.color ?? input.theme.primaryColor) === 'brand') {
        if (input.variant === 'filled') return { ...defaults, background: accent, hover, color: ink }
        if (input.variant === 'light' || input.variant === 'subtle' || input.variant === 'outline') {
          return { ...defaults, color: accent, hover: 'var(--accent-soft)' }
        }
      }
      return defaults
    },
  })
}
