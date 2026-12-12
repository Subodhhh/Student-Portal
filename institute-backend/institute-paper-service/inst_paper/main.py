from institute_common.appfactory import create_app

from inst_paper.routes import bulk_imports, bulk_uploads, internal, paper_reads, papers, review_drafts, taxonomy

app = create_app("paper", "Institute Question and Paper Service", [papers.router, review_drafts.router, taxonomy.router, bulk_uploads.router, bulk_imports.router, paper_reads.router], internal_routers=[internal.router])
