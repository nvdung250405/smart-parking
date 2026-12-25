import js from "@eslint/js";
import globals from "globals";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

const NO_TESTS_IMPORT_PATTERN = {
  group: ["**/tests/**", "../tests/**", "../../tests/**", "../../../tests/**"],
  message: "Production source files in src/ must not import from tests/.",
};

export default tseslint.config(
  { ignores: ["dist", "node_modules", "playwright-report", "test-results", "coverage"] },
  {
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    files: ["**/*.{ts,tsx}"],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
    },
    plugins: {
      "react-hooks": reactHooks,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      "@typescript-eslint/no-explicit-any": "error",
      "@typescript-eslint/consistent-type-imports": [
        "error",
        { prefer: "type-imports" },
      ],
      "no-warning-comments": [
        "error",
        { terms: ["todo", "fixme", "hack", "xxx"], location: "start" },
      ],
    },
  },
  {
    files: ["src/**/*.{ts,tsx}"],
    rules: {
      "no-restricted-imports": [
        "error",
        {
          patterns: [NO_TESTS_IMPORT_PATTERN],
        },
      ],
    },
  },
  {
    files: ["src/features/zone-editor/**/*.{ts,tsx}"],
    rules: {
      "no-restricted-imports": [
        "error",
        {
          patterns: [
            NO_TESTS_IMPORT_PATTERN,
            {
              group: ["../live-monitor*", "../violations*", "../system-health*"],
              message: "Cross-feature imports are forbidden; share via src/components, src/hooks, or src/lib.",
            },
          ],
        },
      ],
    },
  },
  {
    files: ["src/features/violations/**/*.{ts,tsx}"],
    rules: {
      "no-restricted-imports": [
        "error",
        {
          patterns: [
            NO_TESTS_IMPORT_PATTERN,
            {
              group: ["../live-monitor*", "../zone-editor*", "../system-health*"],
              message: "Cross-feature imports are forbidden; share via src/components, src/hooks, or src/lib.",
            },
          ],
        },
      ],
    },
  },
  {
    files: ["src/features/system-health/**/*.{ts,tsx}"],
    rules: {
      "no-restricted-imports": [
        "error",
        {
          patterns: [
            NO_TESTS_IMPORT_PATTERN,
            {
              group: ["../live-monitor*", "../zone-editor*", "../violations*"],
              message: "Cross-feature imports are forbidden; share via src/components, src/hooks, or src/lib.",
            },
          ],
        },
      ],
    },
  },
  {
    files: ["src/features/live-monitor/**/*.{ts,tsx}"],
    rules: {
      "no-restricted-imports": [
        "error",
        {
          patterns: [
            NO_TESTS_IMPORT_PATTERN,
            {
              group: [
                "../zone-editor*",
                "../system-health*",
                "../violations/*",
                "!../violations/ViolationDetailModal",
              ],
              message: "Only ViolationDetailModal is allowlisted from features/violations.",
            },
          ],
        },
      ],
    },
  },
  {
    files: ["tests/e2e/**/*.ts", "*.config.ts"],
    languageOptions: {
      globals: {
        ...globals.node,
        ...globals.browser,
      },
    },
  },
);
