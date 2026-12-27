"""The statement a release was published with, for an app that puts its own amounts beside the plan. It is a contract of
its own: a reader of epm.v1 needs none of it. Called on the server only."""

import frappe

from financial_budget.api.epm_v1 import permitted_release
from financial_budget.financial_budget import classification

SCHEMA = "epm.classification.v1"
CONFLICT = "CONFLICT"


def read_classification(company, release_id):
	"""status: VERIFIED, `mapping` answers resolve(account, cost center).code and has the template in `definition`, both
	as they were when the plan was approved; LEGACY_UNVERIFIED, the plan is from before they were kept, and there is
	no mapping; CONFLICT, the copy is not the one that was released.

	An account or a cost center made later has the status Unmapped and the unclassified line of its root."""
	release = permitted_release(company, release_id)
	plan = frappe.get_doc("Plan Version", release.plan_version)
	whole = classification.is_whole(plan, release)
	mapping = classification.published(plan) if whole else None
	return frappe._dict(
		schema_version=SCHEMA,
		company=company,
		release_id=release.name,
		plan_version=plan.name,
		status=CONFLICT if not whole else classification.VERIFIED if mapping else classification.UNVERIFIED,
		digest=plan.classification_digest,
		mapping_revision=mapping.hash if mapping else None,
		mapping=mapping,
	)
