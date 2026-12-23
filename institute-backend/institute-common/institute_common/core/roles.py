"""The five institute roles and their permissions (single source of truth).

Scope semantics
  SUPER_ADMIN, ADMIN  platform-wide (no provider/branch)
  PROVIDER_ADMIN      one provider (all of its branches)
  BRANCH_ADMIN        one provider + one branch
  TEACHER             one provider; reaches branch/subject/batch data only
                      through explicit teaching assignments
"""
from enum import Enum


class Role(str, Enum):
    SUPER_ADMIN = "SUPER_ADMIN"
    ADMIN = "ADMIN"
    PROVIDER_ADMIN = "PROVIDER_ADMIN"
    BRANCH_ADMIN = "BRANCH_ADMIN"
    TEACHER = "TEACHER"


GLOBAL_ROLES = {Role.SUPER_ADMIN, Role.ADMIN}
MFA_ROLES = {Role.SUPER_ADMIN, Role.ADMIN, Role.PROVIDER_ADMIN, Role.BRANCH_ADMIN}
# Higher number = more authority; used for dashboard selection and anti-escalation.
RANK = {Role.SUPER_ADMIN: 5, Role.ADMIN: 4, Role.PROVIDER_ADMIN: 3, Role.BRANCH_ADMIN: 2, Role.TEACHER: 1}

# Roles an actor may grant/modify. Default deny: absent = nothing.
MANAGEABLE_ROLES = {
    Role.SUPER_ADMIN: {Role.SUPER_ADMIN, Role.ADMIN, Role.PROVIDER_ADMIN, Role.BRANCH_ADMIN, Role.TEACHER},
    Role.ADMIN: {Role.ADMIN, Role.PROVIDER_ADMIN, Role.BRANCH_ADMIN, Role.TEACHER},
    Role.PROVIDER_ADMIN: {Role.BRANCH_ADMIN, Role.TEACHER},
    Role.BRANCH_ADMIN: {Role.TEACHER},
    Role.TEACHER: set(),
}


def scope_is_valid(role: Role, provider_id, branch_id) -> bool:
    if role in GLOBAL_ROLES:
        return provider_id is None and branch_id is None
    if role == Role.PROVIDER_ADMIN:
        return provider_id is not None and branch_id is None
    if role == Role.BRANCH_ADMIN:
        return provider_id is not None and branch_id is not None
    return provider_id is not None and branch_id is None  # TEACHER


_ALL = {
    "provider.create", "provider.read", "provider.update", "provider.deactivate",
    "branch.create", "branch.read", "branch.update", "branch.deactivate",
    "staff.create", "staff.read", "staff.update", "staff.deactivate", "staff.assign_role",
    "student.read", "student.create", "student.link",
    "subject.manage", "batch.manage", "enrollment.manage",
    "enrollment.transfer_request", "enrollment.transfer_approve", "teaching.assign",
    "question.read", "question.manage",
    "taxonomy.manage",       # create/rename/retire chapters, topics, subtopics and approve aliases for a provider
    "paper.upload", "paper.create", "paper.approve", "paper.publish", "paper.read",
    "paper.override_status",
    "examplan.manage", "exam.read", "exam.generate", "exam.schedule", "exam.publish",
    "test.create",
    "result.read", "result.correct", "result.correct.own",
    "analytics.read", "notification.manage", "notification.read",
    "support.manage", "billing.read", "billing.routine", "billing.refund", "billing.adjust",
    "billing.pay",              # pay an invoice online
    "billing.refund_request",   # ask for a refund (billing.refund approves it)
    "billing.renewal_request",  # an institute asks to continue students
    "billing.renewal_confirm",  # platform staff confirm that request
    "billing.overview",         # billing of ALL institutes on one screen
    "settings.platform", "settings.provider", "settings.branch", "audit.read",
}

ROLE_PERMISSIONS: dict[Role, set[str]] = {
    Role.SUPER_ADMIN: set(_ALL),
    Role.ADMIN: _ALL - {
        "result.correct", "result.correct.own", "billing.refund", "billing.adjust",
        "billing.pay", "billing.renewal_request", "billing.overview",
        "settings.platform",
    },
    Role.PROVIDER_ADMIN: {
        "provider.read", "provider.update",
        "branch.create", "branch.read", "branch.update", "branch.deactivate",
        "staff.create", "staff.read", "staff.update", "staff.deactivate", "staff.assign_role",
        "student.read", "student.create", "student.link",
        "subject.manage", "batch.manage", "enrollment.manage",
        "enrollment.transfer_request", "enrollment.transfer_approve", "teaching.assign",
        "question.read", "question.manage", "taxonomy.manage",
        "paper.upload", "paper.create", "paper.approve", "paper.publish", "paper.read",
        "paper.override_status",     # of the provider's own papers only (Principal.can matches the provider); never a platform paper
        "examplan.manage", "test.create", "exam.read", "exam.generate", "exam.schedule", "exam.publish",
        "result.read", "result.correct.own", "analytics.read", "notification.manage", "notification.read",
        "support.manage", "billing.read", "billing.pay", "billing.renewal_request",
        "settings.provider", "settings.branch", "audit.read",
    },
    Role.BRANCH_ADMIN: {
        "provider.read", "branch.read", "branch.update",
        "staff.create", "staff.read", "staff.update", "staff.deactivate", "staff.assign_role",
        "student.read", "student.create", "student.link",
        "subject.manage", "batch.manage", "enrollment.manage", "enrollment.transfer_request",
        "teaching.assign",
        "question.read", "question.manage",
        "paper.upload", "paper.create", "paper.approve", "paper.publish", "paper.read",
        "test.create",   # Daily and Weekly Tests for the admin's own branch only (Principal.can matches the branch)
        "exam.read", "exam.generate", "exam.schedule", "exam.publish",
        "result.read", "result.correct.own", "analytics.read", "notification.manage", "notification.read",
        "support.manage", "settings.branch",
        "billing.read",     # read only, see services/money.may_read_billing
    },
    Role.TEACHER: {
        "provider.read", "branch.read", "student.read",
        "question.read", "question.manage",
        "paper.upload", "paper.create", "paper.approve", "paper.publish", "paper.read",
        # No test.create: teachers upload and contribute papers and see the scheduled tests of what they teach, but never create tests.
        "exam.read", "result.read", "result.correct.own", "analytics.read", "notification.read",
    },
}
