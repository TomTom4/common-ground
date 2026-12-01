"""Byte-exact edits: everything outside the edited span must stay identical."""

import pytest

from common_ground.hcl_patch import BlockNotFound, HclDocument, PatchError

ORDERS = ("resource", "google_cloud_run_v2_service", "orders")

SOURCE = '''\
# Hand-written: header comment.
resource "google_cloud_run_v2_service" "orders" {
  name     = "orders"   # keep me
  location = "europe-west1"
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    containers {
      image = "orders:latest"
    }
  }
}

# The database.
resource "google_sql_database_instance" "main" {
    name = "main"     // odd indentation, kept as is
    database_version = "POSTGRES_16"
}
'''


def doc() -> HclDocument:
    return HclDocument(SOURCE)


class TestSetAttribute:
    def test_replace_existing_value_touches_only_the_value(self):
        out = doc().set_attribute(ORDERS, "ingress", '"INGRESS_TRAFFIC_INTERNAL_ONLY"').text
        assert out == SOURCE.replace(
            'ingress  = "INGRESS_TRAFFIC_ALL"', 'ingress  = "INGRESS_TRAFFIC_INTERNAL_ONLY"'
        )

    def test_replace_keeps_trailing_comment(self):
        out = doc().set_attribute(ORDERS, "name", '"orders-v2"').text
        assert '  name     = "orders-v2"   # keep me\n' in out
        assert out.replace('"orders-v2"', '"orders"', 1) == SOURCE

    def test_add_new_attribute_after_the_last_one_aligned_with_its_group(self):
        out = doc().set_attribute(ORDERS, "description", '"Orders API"').text
        assert out == SOURCE.replace(
            '  ingress  = "INGRESS_TRAFFIC_ALL"\n',
            '  ingress  = "INGRESS_TRAFFIC_ALL"\n  description = "Orders API"\n',
        )

    def test_add_attribute_in_nested_block_follows_its_indentation(self):
        out = doc().set_attribute(ORDERS + ("template", "containers"), "port", "8080").text
        assert out == SOURCE.replace(
            '      image = "orders:latest"\n',
            '      image = "orders:latest"\n      port  = 8080\n',
        )

    def test_missing_nested_block_is_created(self):
        out = doc().set_attribute(ORDERS + ("template", "scaling"), "min_instance_count", "1").text
        assert out == SOURCE.replace(
            '      image = "orders:latest"\n    }\n',
            '      image = "orders:latest"\n    }\n    scaling {\n      min_instance_count = 1\n    }\n',
        )

    def test_odd_indentation_is_respected(self):
        main = ("resource", "google_sql_database_instance", "main")
        out = HclDocument(SOURCE).set_attribute(main, "region", '"europe-west1"').text
        assert '    database_version = "POSTGRES_16"\n    region = "europe-west1"\n}' in out

    def test_chained_edits(self):
        out = (
            doc()
            .set_attribute(ORDERS, "ingress", '"INGRESS_TRAFFIC_INTERNAL_ONLY"')
            .set_attribute(ORDERS + ("template", "scaling"), "max_instance_count", "5")
            .text
        )
        assert 'ingress  = "INGRESS_TRAFFIC_INTERNAL_ONLY"' in out
        assert "    scaling {\n      max_instance_count = 5\n    }\n" in out

    def test_unknown_top_block(self):
        with pytest.raises(BlockNotFound):
            doc().set_attribute(("resource", "google_cloud_run_v2_service", "nope"), "x", "1")

    def test_invalid_value_is_rejected_and_file_untouched(self):
        d = doc()
        with pytest.raises(PatchError):
            d.set_attribute(ORDERS, "ingress", '"unclosed')
        assert d.text == SOURCE


class TestBlocks:
    def test_append_block_separated_by_one_blank_line(self):
        block = 'resource "google_sql_database_instance" "analytics" {\n  name = "analytics"\n}\n'
        assert doc().append_block(block).text == SOURCE + "\n" + block

    def test_append_to_empty_file(self):
        block = 'resource "x" "y" {\n}\n'
        assert HclDocument("").append_block(block).text == block

    def test_remove_block_takes_its_attached_comment_and_one_blank_line(self):
        out = doc().remove_block(("resource", "google_sql_database_instance", "main")).text
        assert out == SOURCE.split("\n# The database.")[0]  # file still ends with one newline

    def test_remove_first_block_keeps_detached_header(self):
        src = "# file header\n\n" + SOURCE.split("\n", 1)[1]
        out = HclDocument(src).remove_block(ORDERS).text
        assert out.startswith("# file header\n\n# The database.\n")

    def test_has_block(self):
        assert doc().has_block(ORDERS + ("template",))
        assert not doc().has_block(ORDERS + ("template", "scaling"))


MULTI = '''\
resource "google_cloud_run_v2_service" "billing" {
  tags = [
    "a",
    "b",
  ]
}
'''
BILLING = ("resource", "google_cloud_run_v2_service", "billing")


def test_replace_multiline_value():
    out = HclDocument(MULTI).set_attribute(BILLING, "tags", '["c"]').text
    assert out == 'resource "google_cloud_run_v2_service" "billing" {\n  tags = ["c"]\n}\n'


def test_insert_after_multiline_value():
    out = HclDocument(MULTI).set_attribute(BILLING, "name", '"billing"').text
    assert out == MULTI.replace("  ]\n", '  ]\n  name = "billing"\n')


class TestChildBlocks:
    def test_append_child_block_after_existing_children_with_indentation(self):
        env = 'env {\n  name  = "A"\n  value = "1"\n}\n'
        out = doc().append_child_block(ORDERS + ("template", "containers"), env).text
        assert out == SOURCE.replace(
            '      image = "orders:latest"\n',
            '      image = "orders:latest"\n      env {\n        name  = "A"\n        value = "1"\n      }\n',
        )

    def test_append_child_block_twice_keeps_both(self):
        env = 'env {\n  name = "{n}"\n}\n'
        d = doc()
        for n in ("A", "B"):
            d = d.append_child_block(ORDERS + ("template", "containers"), env.replace("{n}", n))
        assert d.text.index('name = "A"') < d.text.index('name = "B"')

    def test_append_child_block_creates_missing_parents(self):
        out = doc().append_child_block(ORDERS + ("template", "volumes"), 'x {\n}\n').text
        assert "    volumes {\n      x {\n      }\n    }\n  }\n}\n" in out

    def test_remove_child_block_matching_a_predicate(self):
        env = lambda n: f'env {{\n  name = "{n}"\n}}\n'
        d = doc()
        for n in ("A", "B"):
            d = d.append_child_block(ORDERS + ("template", "containers"), env(n))
        out = d.remove_child_blocks(
            ORDERS + ("template", "containers"), "env", lambda body: '"A"' in body
        ).text
        assert 'name = "A"' not in out
        assert 'name = "B"' in out
        assert out == doc().append_child_block(ORDERS + ("template", "containers"), env("B")).text
