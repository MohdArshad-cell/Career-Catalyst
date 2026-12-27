"""Advisory preflight only. The rendered PDF remains authoritative."""

PAGE_LIMIT = {"one_page": 1, "two_page": 2}
# Conservative estimates in printable characters, including heading allowances.
CAPACITY = {"classic": 3100, "modern_line": 3300, "one_column": 3600, "base_template": 3200,
            "elegant": 2850, "professional": 3200}
