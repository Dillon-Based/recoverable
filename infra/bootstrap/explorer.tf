# us-east-1 resource inventory, consumed by Discovery (epic-discovery) to find
# Unmanaged Resources. It lives here so teardown never removes it.

resource "aws_resourceexplorer2_index" "local" {
  type = "LOCAL"
}

resource "aws_resourceexplorer2_view" "default" {
  name         = "recoverable"
  default_view = true

  included_property {
    name = "tags"
  }

  depends_on = [aws_resourceexplorer2_index.local]
}
