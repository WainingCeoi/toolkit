import js from '@eslint/js'
import globals from 'globals'
import babelParser from '@babel/eslint-parser'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'

const tsLanguageOptions = (plugins) => ({
  ecmaVersion: 2023,
  sourceType: 'module',
  globals: { ...globals.browser },
  parser: babelParser,
  parserOptions: {
    requireConfigFile: false,
    babelOptions: { babelrc: false, configFile: false, parserOpts: { plugins } },
  },
})

const tsRules = {
  ...reactHooks.configs.recommended.rules,
  'react-refresh/only-export-components': ['warn', { allowConstantExport: true }],
  // Off because Bun checks them: Babel has no type info, so both misfire on type-only names.
  'no-unused-vars': 'off',
  'no-undef': 'off',
}

const tsPlugins = { 'react-hooks': reactHooks, 'react-refresh': reactRefresh }

export default [
  { ignores: ['dist/**'] },
  js.configs.recommended,
  {
    files: ['*.config.{js,ts}', 'eslint.config.js'],
    languageOptions: { globals: { ...globals.node } },
  },
  {
    files: ['src/**/*.ts', 'scripts/*.ts'],
    languageOptions: tsLanguageOptions(['typescript']), // no jsx: in .ts, <T>expr is a cast
    plugins: tsPlugins,
    rules: tsRules,
  },
  {
    files: ['src/**/*.tsx'],
    languageOptions: tsLanguageOptions(['typescript', 'jsx']),
    plugins: tsPlugins,
    rules: tsRules,
  },
]
