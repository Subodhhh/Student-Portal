from institute_common.appfactory import create_app

from inst_operations.routes import billing_setup, internal, online_payments, ops, refunds, renewals, student_fees

app = create_app("operations", "Institute Operations Service",
                 [ops.router, billing_setup.router, renewals.router, online_payments.router, refunds.router, student_fees.router],
                 internal_routers=[internal.router])
