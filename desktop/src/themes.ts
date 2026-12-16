export interface Theme {
  swatch: string;
  dark?: boolean;
  vars: Record<string, string>;
}

const light = {
  '--ink': '#1d2026',
  '--soft': '#59616d',
  '--sub': '#737984',
  '--line': '#e7e8ea',
  '--edge': '#dcdee2',
  '--pale': '#f7f8f9',
  '--hover': '#eef0f2',
  '--sheet': '#ffffff',
  '--rail': '#f8f9fa',
  '--paperbg': '#eceef1',
  '--bubble': '#f2f3f5',
  '--shadow': '#1a213614',
};

const theme = (swatch: string, vars: Record<string, string>, dark = false): Theme => ({
  swatch,
  dark,
  vars: { ...light, ...vars },
});

export const THEMES: Record<string, Theme> = {
  Still: theme('#e95332', { '--brand': '#e95332', '--on': '#d24020', '--wash': '#ffebe4' }),
  Fieldnotes: theme('#997134', {
    '--brand': '#997134',
    '--on': '#7f5a22',
    '--wash': '#f4ead1',
    '--rail': '#f7f5ee',
    '--sheet': '#fffef9',
    '--paperbg': '#ebe7dc',
  }),
  Margin: theme('#3368dc', { '--brand': '#3368dc', '--on': '#2458c7', '--wash': '#e0ebff', '--rail': '#f3f7fc' }),
  Moss: theme('#337857', {
    '--brand': '#337857',
    '--on': '#27694a',
    '--wash': '#d7ecdf',
    '--rail': '#eef4ef',
    '--sheet': '#fffffb',
  }),
  Prism: theme('#7653d3', { '--brand': '#7653d3', '--on': '#6440c4', '--wash': '#ebe4ff', '--rail': '#f8f6ff' }),
  Night: theme(
    '#f07a54',
    {
      '--ink': '#e9eaee',
      '--soft': '#b2b6bf',
      '--sub': '#8c919c',
      '--line': '#2b2e35',
      '--edge': '#3a3e47',
      '--pale': '#1d2026',
      '--hover': '#262a31',
      '--sheet': '#16181c',
      '--rail': '#111316',
      '--paperbg': '#0d0e11',
      '--bubble': '#24272e',
      '--shadow': '#00000055',
      '--brand': '#f07a54',
      '--on': '#ff9473',
      '--wash': '#3a2219',
    },
    true,
  ),
};

export const TAG_COLORS = ['#7653d3', '#16a085', '#3368dc', '#e67e22', '#e0457b', '#997134', '#5f6b7a', '#d63b3b'];
