// static/js/main.js - 完整菜单配置

var menuData = [
    { name: '🏠 首页', url: '/' },
    {
        name: '📊 碳核算管理',
        children: [
            { name: '排放源配置', url: '/emission_source' },
            { name: '排放因子配置', url: '/emission_factor' },
            { name: '运营组织碳核算', url: '/organization' },
            { name: '运输链碳核算', url: '/transport_chain' },
            { name: '产品碳足迹核算', url: '/product_footprint' },
            { name: '统一核算服务', url: '/accounting?view=rules' }
        ]
    },
    {
        name: '🌿 碳减排管理',
        children: [
            { name: '碳减排概览', url: '/reduction_overview' },
            { name: '碳减排目标', url: '/reduction_target' },
            { name: '碳排放预测', url: '/reduction_forecast' },
            { name: '碳减排措施', url: '/reduction_measure' }
        ]
    },
    {
        name: '💰 碳金融管理',
        children: [
            { name: '项目登记', url: '/carbon_finance/asset_development' },
            { name: '材料审核', url: '/carbon_finance/asset_development?view=audit' },
            { name: '资产台账', url: '/carbon_finance/asset_development?view=ledger' },
            { name: '履约测算', url: '/carbon_finance/asset_development?view=compliance' }
        ]
    },
    {
        name: '📈 碳评价管理',
        children: [
            { name: '指标看板', url: '/reduction_overview?view=board' },
            { name: '强度对标', url: '/reduction_overview?view=benchmark' },
            { name: '构成分析', url: '/reduction_overview?view=structure' },
            { name: '进度跟踪', url: '/reduction_overview?view=progress' }
        ]
    },
    {
        name: '⚙️ 系统管理',
        children: [
            { name: '用户管理', url: '/settings' },
            { name: '参数配置', url: '/settings?view=params' },
            { name: '数据维护', url: '/settings?view=data' },
            { name: '日志审计', url: '/settings?view=log' }
        ]
    }
];

// ===== 渲染菜单 =====
function renderMenu() {
    var container = document.getElementById('navMenu');
    if (!container) return;
    container.innerHTML = '';
    var currentPath = window.location.pathname + window.location.search;
    // 统一核算服务的四个视图共用一个菜单入口，按页面内选项卡切换
    function urlMatch(target, cur) {
        if (target === cur) return true;
        if (target.indexOf('/accounting') === 0 && cur.indexOf('/accounting') === 0) return true;
        return false;
    }
    menuData.forEach(function(item) {
        var wrapper = document.createElement('div');
        wrapper.className = 'menu-item';
        var btn = document.createElement('button');
        btn.className = 'menu-btn';
        var isActive = false;
        if (item.url && currentPath === item.url) isActive = true;
        if (item.children) {
            item.children.forEach(function(child) {
                if (urlMatch(child.url, currentPath)) isActive = true;
            });
        }
        if (isActive) btn.classList.add('active');
        var label = document.createElement('span');
        label.textContent = item.name;
        btn.appendChild(label);
        if (item.children) {
            var arrow = document.createElement('span');
            arrow.className = 'arrow open';
            arrow.textContent = '▼';
            btn.appendChild(arrow);
            btn.onclick = function(e) {
                e.stopPropagation();
                var submenu = this.parentElement.querySelector('.submenu');
                var arrowEl = this.querySelector('.arrow');
                if (submenu) {
                    submenu.classList.toggle('open');
                    if (arrowEl) arrowEl.classList.toggle('open');
                }
            };
            var submenu = document.createElement('div');
            submenu.className = 'submenu open';
            item.children.forEach(function(child) {
                var subBtn = document.createElement('button');
                subBtn.className = 'sub-btn';
                if (urlMatch(child.url, currentPath)) subBtn.classList.add('active');
                subBtn.textContent = child.name;
                subBtn.onclick = function(e) {
                    e.stopPropagation();
                    window.location.href = child.url;
                };
                submenu.appendChild(subBtn);
            });
            wrapper.appendChild(btn);
            wrapper.appendChild(submenu);
        } else {
            btn.onclick = function() { window.location.href = item.url; };
            wrapper.appendChild(btn);
        }
        container.appendChild(wrapper);
    });
}

// ===== 页面加载完成后渲染菜单 =====
document.addEventListener('DOMContentLoaded', function() {
    renderMenu();
});