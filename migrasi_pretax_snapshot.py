env.cr.execute("""
    UPDATE sale_order
       SET x_original_contract_value = amount_untaxed,
           x_last_contract_value = amount_untaxed
     WHERE state = 'sale'
       AND x_original_contract_value IS NOT NULL
       AND x_original_contract_value <> 0
""")
print("Snapshot SO diperbarui:", env.cr.rowcount)
env.flush_all()
env.cr.commit()
env['sale.order'].invalidate_model(['x_original_contract_value', 'x_last_contract_value'])
projects = env['project.project'].with_context(active_test=False).search([])
projects.invalidate_recordset()
projects._compute_x_contract_value()
projects._compute_x_invoice_progress()
env.flush_all()
env.cr.commit()
print("Project dihitung ulang:", len(projects))
