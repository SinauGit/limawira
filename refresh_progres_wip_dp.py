Project = env['project.project'].with_context(active_test=False)
total = Project.search_count([('x_global_project_number', '!=', False)])
Project._cron_update_wip_release_status()
print("WIP dihitung ulang:", total)
if 'dp.release.config' in env:
    Project._cron_update_dp_release_status()
    print("DP dihitung ulang:", total)
env.flush_all()
env.cr.commit()
masters = Project.search([('x_is_master_project', '=', True), ('x_global_project_number', '!=', False)])
print("Master project:", len(masters))
print("WIP eligible:", len(masters.filtered(lambda p: p.x_wip_release_state == 'eligible')))
if 'dp.release.config' in env:
    print("DP eligible:", len(masters.filtered(lambda p: p.x_dp_release_state == 'eligible')))
