{
    'name': 'DP to Sales Release',
    'version': '18.0.1.0.0',
    'author': 'Rizky Abdi S.H',
    'website': 'https://lui.co.id',
    'company': 'Pt Lintang Utama Infotek',
    'license': 'LGPL-3',
    'depends': [
        'lww_wip_release',
    ],
    'data': [
        'security/dp_release_security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'data/ir_cron_data.xml',
        'views/dp_release_config_views.xml',
        'views/project_project_views.xml',
        'views/dp_release_batch_views.xml',
        'views/dp_dashboard_views.xml',
        'wizard/dp_release_wizard_views.xml',
        'views/dp_release_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'lww_dp_release/static/src/dp_dashboard/dp_dashboard.js',
            'lww_dp_release/static/src/dp_dashboard/dp_dashboard.xml',
            'lww_dp_release/static/src/dp_dashboard/dp_dashboard.scss',
        ],
    },
    'installable': True,
    'application': False,
}
