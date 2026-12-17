#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安卓多开管家 Android MultiBox - 第一阶段可运行预览版。
依赖：Windows 10/11、Python 3.10+（或打包后的程序）、Android SDK Emulator/Platform-tools。
"""
from __future__ import annotations
import csv, json, os, re, shutil, socket, subprocess, sys, threading, time, uuid, zipfile, tempfile
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

APP_NAME = "安卓多开管家"
ROOT = Path(os.environ.get("APPDATA", str(Path.home()))) / "AndroidMultiBox"
CONFIG = ROOT / "config.json"
CONTACTS = ROOT / "contacts"
DEFAULT_IMAGE = "system-images;android-33;google_apis;x86_64"


def find_sdk_tool(name: str) -> str | None:
    candidates = []
    for env in ("ANDROID_SDK_ROOT", "ANDROID_HOME"):
        if os.environ.get(env):
            base = Path(os.environ[env]); candidates += [base / "platform-tools" / (name + (".exe" if os.name == "nt" else "")), base / "cmdline-tools" / "latest" / "bin" / (name + (".bat" if os.name == "nt" else "")), base / "tools" / "bin" / (name + (".bat" if os.name == "nt" else ""))]
    found = shutil.which(name) or shutil.which(name + (".exe" if os.name == "nt" else ""))
    if found: return found
    for p in candidates:
        if p.exists(): return str(p)
    return None


def run_cmd(args, timeout=90, input_text=None):
    try:
        p = subprocess.run(args, input=input_text, text=True, capture_output=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e: return 1, str(e)


def parse_vcard(text: str):
    people=[]; current=None
    for line in text.replace('\r\n','\n').replace('\r','\n').split('\n'):
        if line.strip().upper()=="BEGIN:VCARD": current={"name":"","phone":""}
        elif line.strip().upper()=="END:VCARD":
            if current and current["phone"]: people.append(current)
            current=None
        elif current is not None:
            key, sep, val=line.partition(':')
            if not sep: continue
            key=key.upper(); val=val.strip()
            if key.startswith("FN") or key.startswith("N;CHARSET") or key=="N":
                if not current["name"]: current["name"]=val.replace(';',' ').strip()
            elif key.startswith("TEL") and not current["phone"]: current["phone"]=val
    return dedupe_people(people)


def dedupe_people(people):
    out=[]; seen=set()
    for p in people:
        name=str(p.get('name','')).strip(); phone=str(p.get('phone','')).strip()
        norm=re.sub(r'[^\d+]','',phone)
        if norm and norm not in seen:
            seen.add(norm); out.append({'name':name or phone,'phone':phone})
    return out


def load_contacts(path: str):
    ext=Path(path).suffix.lower()
    if ext in ('.vcf','.vcard'):
        return parse_vcard(Path(path).read_text(encoding='utf-8-sig',errors='replace'))
    if ext=='.csv':
        rows=[]
        with open(path,'r',encoding='utf-8-sig',newline='') as f:
            sample=f.read(2048); f.seek(0)
            try: dialect=csv.Sniffer().sniff(sample)
            except csv.Error: dialect=csv.excel
            reader=csv.DictReader(f,dialect=dialect)
            for row in reader:
                low={str(k).strip().lower():str(v or '').strip() for k,v in row.items() if k}
                name=next((low[k] for k in ('name','姓名','full name','fullname') if low.get(k)), '')
                phone=next((low[k] for k in ('phone','telephone','mobile','number','电话','手机号','号码') if low.get(k)), '')
                if phone: rows.append({'name':name or phone,'phone':phone})
        return dedupe_people(rows)
    raise ValueError('仅支持 CSV、VCF 文件')


def make_vcard(people):
    def esc(s): return str(s).replace('\\','\\\\').replace(';','\\;').replace(',','\\,').replace('\n','\\n')
    lines=[]
    for p in people:
        lines += ['BEGIN:VCARD','VERSION:3.0',f"FN:{esc(p['name'])}",f"TEL;TYPE=CELL:{esc(p['phone'])}",'END:VCARD']
    return '\r\n'.join(lines)+'\r\n'



class MultiBoxApp(tk.Tk):
    def __init__(self):
        super().__init__(); self.title(f"{APP_NAME}  Android MultiBox"); self.geometry('1120x720'); self.minsize(980,620)
        ROOT.mkdir(parents=True,exist_ok=True); CONTACTS.mkdir(parents=True,exist_ok=True)
        self.data=self.load_config(); self.avdmanager=find_sdk_tool('avdmanager'); self.adb=find_sdk_tool('adb'); self.emulator=find_sdk_tool('emulator')
        self.selected_contacts=[]; self.last_refresh=0
        for inst in self.data.get('instances', []):
            inst.setdefault('proxy', {'enabled': False, 'type': 'HTTP', 'host': '', 'port': '', 'username': '', 'password': ''})
        self.build_ui(); self.refresh_all(); self.after(5000,self.periodic_refresh)

    def load_config(self):
        if CONFIG.exists():
            try:
                d=json.loads(CONFIG.read_text(encoding='utf-8'))
                if isinstance(d.get('instances'),list): return d
            except Exception: pass
        return {'instances':[],'groups':[]}

    def save_config(self):
        CONFIG.write_text(json.dumps(self.data,ensure_ascii=False,indent=2),encoding='utf-8')

    def build_ui(self):
        style=ttk.Style(self); style.configure('Treeview',rowheight=30,font=('Microsoft YaHei UI',10)); style.configure('Treeview.Heading',font=('Microsoft YaHei UI',10,'bold'))
        top=ttk.Frame(self,padding=12); top.pack(fill='x')
        ttk.Label(top,text='安卓多开管家',font=('Microsoft YaHei UI',20,'bold')).pack(side='left')
        self.sdk_label=ttk.Label(top,text='正在检测 Android SDK…'); self.sdk_label.pack(side='right')
        stats=ttk.Frame(self,padding=(12,0,12,10)); stats.pack(fill='x')
        self.stats_label=ttk.Label(stats,text='实例 0  |  运行中 0  |  分组 0',font=('Microsoft YaHei UI',10)); self.stats_label.pack(side='left')
        self.resource_label=ttk.Label(stats,text='资源监控：等待读取'); self.resource_label.pack(side='right')
        body=ttk.Frame(self,padding=(12,0,12,8)); body.pack(fill='both',expand=True)
        cols=('name','group','avd','status','default','proxy')
        self.tree=ttk.Treeview(body,columns=cols,show='headings',selectmode='extended')
        for c,t,w in [('name','实例名称',190),('group','分组',110),('avd','AVD 名称',190),('status','运行状态',100),('default','默认实例',90),('proxy','代理状态',130)]: self.tree.heading(c,text=t); self.tree.column(c,width=w,anchor='center')
        self.tree.pack(side='left',fill='both',expand=True)
        sb=ttk.Scrollbar(body,orient='vertical',command=self.tree.yview); sb.pack(side='right',fill='y'); self.tree.configure(yscrollcommand=sb.set)
        bar=ttk.Frame(self,padding=12); bar.pack(fill='x')
        actions=[('创建实例',self.create_instance),('删除实例',self.delete_instance),('启动实例',self.start_selected),('关闭实例',self.stop_selected),('重启实例',self.reboot_selected),('设置默认',self.set_default),('按组启动',self.start_group),('刷新状态',self.refresh_all)]
        for label,fn in actions: ttk.Button(bar,text=label,command=fn).pack(side='left',padx=3,pady=3)
        bar2=ttk.Frame(self,padding=(12,0,12,10)); bar2.pack(fill='x')
        for label,fn in [('批量安装 APK',self.install_apk),('备份实例',self.backup_instance),('恢复实例',self.restore_instance),('应用管理/卸载',self.manage_apps),('代理设置',self.configure_proxy),('测试代理端口',self.test_proxy_endpoint),('导入通讯录',self.import_contacts),('SDK/环境检测',self.check_environment),('导出诊断报告',self.export_diagnostics),('使用说明',self.show_help)]: ttk.Button(bar2,text=label,command=fn).pack(side='left',padx=3)
        self.log=tk.Text(self,height=8,wrap='word',font=('Consolas',9),state='disabled'); self.log.pack(fill='x',padx=12,pady=(0,10))
        self.log_msg('程序已启动。实例配置保存在本机：'+str(CONFIG))
        self.tree.bind('<Double-1>',lambda e:self.start_selected())

    def log_msg(self,msg):
        self.log.configure(state='normal'); self.log.insert('end',time.strftime('[%H:%M:%S] ')+msg+'\n'); self.log.see('end'); self.log.configure(state='disabled')

    def selected_ids(self): return [x for x in self.tree.selection()]
    def selected_instances(self):
        ids=set(self.selected_ids()); return [i for i in self.data['instances'] if i['id'] in ids]
    def group_name(self,n): return f'第 {n} 组'
    def get_group_members(self,g): return [x for x in self.data['instances'] if x['group']==g]

    def refresh_all(self):
        running=self.running_avds(); self.tree.delete(*self.tree.get_children())
        for inst in self.data['instances']:
            status='运行中' if inst['avd'] in running else '已关闭'
            proxy=inst.get('proxy', {}); proxy_text=(proxy.get('type','HTTP')+' '+proxy.get('host','')+':'+str(proxy.get('port',''))) if proxy.get('enabled') else '未启用'
            self.tree.insert('', 'end', iid=inst['id'], values=(inst['name'],self.group_name(inst['group']),inst['avd'],status,'是' if inst.get('default') else '',proxy_text))
        self.stats_label.config(text=f"实例 {len(self.data['instances'])}  |  运行中 {sum(1 for x in self.data['instances'] if x['avd'] in running)}  |  分组 {len(set(x['group'] for x in self.data['instances']))}")
        self.sdk_label.config(text=('ADB：已找到' if self.adb else 'ADB：未配置')+'  |  Emulator：'+('已找到' if self.emulator else '未配置'))
        try:
            import psutil
            self.resource_label.config(text=f"CPU {psutil.cpu_percent()}%  |  内存 {psutil.virtual_memory().percent}%  |  磁盘 {psutil.disk_usage(str(Path.home().anchor)).percent}%")
        except Exception: self.resource_label.config(text='资源监控：需安装 psutil（可选）')

    def periodic_refresh(self): self.refresh_all(); self.after(7000,self.periodic_refresh)

    def running_avds(self):
        if not self.adb: return set()
        code,out=run_cmd([self.adb,'devices','-l'],timeout=10); serials=re.findall(r'^(emulator-\d+)\s+device',out,re.M); names=set()
        for serial in serials:
            c,n=run_cmd([self.adb,'-s',serial,'emu','avd','name'],timeout=5)
            if c==0:
                n=n.strip().splitlines()[0] if n.strip() else ''
                if n: names.add(n)
        return names

    def serial_for_avd(self,avd):
        if not self.adb:return None
        c,out=run_cmd([self.adb,'devices','-l'],timeout=10)
        for serial in re.findall(r'^(emulator-\d+)\s+device',out,re.M):
            _,name=run_cmd([self.adb,'-s',serial,'emu','avd','name'],timeout=5)
            if name.strip().splitlines()[:1]==[avd]: return serial
        return None

    def create_instance(self):
        if not self.avdmanager:
            messagebox.showerror('缺少 Android SDK','未找到 avdmanager。请先安装 Android Studio / Android SDK Command-line Tools、Android Emulator 和 Platform-tools，然后在设置 ANDROID_SDK_ROOT。'); return
        if len(self.data['instances'])>=100: messagebox.showwarning('提示','当前预览版最多登记 100 个实例。'); return
        dlg=tk.Toplevel(self); dlg.title('创建安卓实例'); dlg.resizable(False,False); dlg.transient(self); dlg.grab_set()
        frm=ttk.Frame(dlg,padding=16); frm.pack(fill='both',expand=True)
        ttk.Label(frm,text='实例名称').grid(row=0,column=0,sticky='w',pady=6); name=tk.StringVar(value=f'实例{len(self.data["instances"])+1}')
        ttk.Entry(frm,textvariable=name,width=28).grid(row=0,column=1,pady=6)
        ttk.Label(frm,text='Android 系统镜像包').grid(row=1,column=0,sticky='w',pady=6); image=tk.StringVar(value=DEFAULT_IMAGE)
        ttk.Entry(frm,textvariable=image,width=42).grid(row=1,column=1,pady=6)
        ttk.Label(frm,text='分组按每组 5 个自动安排；需要先安装对应系统镜像。',foreground='#555').grid(row=2,column=0,columnspan=2,sticky='w',pady=8)
        def create():
            nm=name.get().strip(); img=image.get().strip()
            if not nm: messagebox.showwarning('提示','请输入实例名称',parent=dlg); return
            avd='MB_'+re.sub(r'[^A-Za-z0-9_-]','_',nm)+'_'+uuid.uuid4().hex[:4]
            code,out=run_cmd([self.avdmanager,'create','avd','-n',avd,'-k',img,'-d','pixel_2'],timeout=180,input_text='no\n')
            if code!=0: messagebox.showerror('创建失败',out[-2500:],parent=dlg); return
            used={x['group'] for x in self.data['instances']}; group=next((g for g in sorted(used) if len(self.get_group_members(g))<5),None)
            if group is None: group=max(used,default=0)+1
            self.data['instances'].append({'id':uuid.uuid4().hex,'name':nm,'avd':avd,'group':group,'default':len(self.get_group_members(group))==0})
            self.save_config(); self.log_msg(f'已创建 {nm}（{avd}），归入{self.group_name(group)}'); dlg.destroy(); self.refresh_all()
        ttk.Button(frm,text='创建',command=create).grid(row=3,column=0,columnspan=2,pady=10)

    def delete_instance(self):
        items=self.selected_instances()
        if not items: messagebox.showinfo('提示','请先选择实例'); return
        if not messagebox.askyesno('确认删除','将删除所选实例的管理记录及其 AVD 数据。此操作不可撤销，是否继续？'): return
        for x in items:
            if x['avd'] in self.running_avds(): messagebox.showwarning('实例运行中',f"请先关闭 {x['name']}"); return
        for x in items:
            if self.avdmanager: run_cmd([self.avdmanager,'delete','avd','-n',x['avd']],timeout=60)
            self.data['instances'].remove(x)
            members=self.get_group_members(x['group'])
            if members and not any(m.get('default') for m in members): members[0]['default']=True
        self.save_config(); self.log_msg(f'已删除 {len(items)} 个实例'); self.refresh_all()

    def ensure_tools(self):
        if not self.adb or not self.emulator:
            messagebox.showerror('环境未就绪','找不到 adb 或 emulator。请安装 Android SDK Platform-tools 和 Android Emulator，并设置 ANDROID_SDK_ROOT。'); return False
        return True

    def start_one(self,x):
        members=self.get_group_members(x['group']); running=self.running_avds()
        active=next((m for m in members if m['avd'] in running),None)
        if active and active['avd']!=x['avd']:
            messagebox.showwarning('同组互斥',f"{self.group_name(x['group'])} 中 {active['name']} 正在运行。请先关闭它，再启动 {x['name']}。"); return
        if x['avd'] in running: self.log_msg(x['name']+' 已经运行'); return
        cmd=[self.emulator,'-avd',x['avd']]
        proxy=x.get('proxy', {})
        if proxy.get('enabled'):
            if proxy.get('type') != 'HTTP':
                messagebox.showerror('代理类型暂不支持','当前预览版仅能通过 Android Emulator 的 -http-proxy 参数配置 HTTP 代理。SOCKS5、UDP、DNS/IPv6 防泄漏和代理断线强制断网尚未实现；为避免误导，本次不会启动该实例。')
                return
            host=proxy.get('host','').strip(); port=str(proxy.get('port','')).strip()
            if not host or not port.isdigit() or not (1 <= int(port) <= 65535):
                messagebox.showerror('代理配置错误','请检查代理服务器地址和端口。'); return
            cmd += ['-http-proxy', f'http://{host}:{port}']
        subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.log_msg('已发送启动命令：'+x['name']); self.after(4000,self.refresh_all)

    def start_selected(self):
        if not self.ensure_tools(): return
        items=self.selected_instances()
        if len(items)!=1: messagebox.showinfo('提示','请选择一个实例启动'); return
        self.start_one(items[0])

    def stop_one(self,x):
        serial=self.serial_for_avd(x['avd'])
        if not serial: self.log_msg(x['name']+' 已处于关闭状态'); return
        c,out=run_cmd([self.adb,'-s',serial,'emu','kill'],timeout=20)
        self.log_msg(('已关闭 ' if c==0 else '关闭失败 ')+x['name']+(('：'+out.strip()) if c else '')); self.after(2000,self.refresh_all)

    def stop_selected(self):
        if not self.ensure_tools(): return
        items=self.selected_instances()
        if not items: messagebox.showinfo('提示','请先选择实例'); return
        for x in items: self.stop_one(x)

    def reboot_selected(self):
        if not self.ensure_tools(): return
        items=self.selected_instances()
        if len(items)!=1: messagebox.showinfo('提示','请选择一个实例重启'); return
        x=items[0]; serial=self.serial_for_avd(x['avd'])
        if not serial: self.start_one(x); return
        c,out=run_cmd([self.adb,'-s',serial,'reboot'],timeout=10); self.log_msg(('正在重启 ' if c==0 else '重启失败：')+x['name']+' '+out.strip())

    def set_default(self):
        items=self.selected_instances()
        if len(items)!=1: messagebox.showinfo('提示','请选择一个实例'); return
        x=items[0]
        for m in self.get_group_members(x['group']): m['default']=m['id']==x['id']
        self.save_config(); self.refresh_all(); self.log_msg(f"已将 {x['name']} 设为{self.group_name(x['group'])}默认实例")

    def start_group(self):
        items=self.selected_instances()
        if not items: messagebox.showinfo('提示','请先选择该组中的一个实例'); return
        groups={x['group'] for x in items}
        if len(groups)!=1: messagebox.showinfo('提示','请选择同一个分组中的实例'); return
        g=next(iter(groups)); members=self.get_group_members(g); choice=next((x for x in members if x['id'] in {i['id'] for i in items}),None)
        if len(items)==1 and not choice.get('default'):
            if messagebox.askyesno('启动分组',f"启动所选实例 {choice['name']}？\n选择“否”则启动默认实例。") is False: choice=next((m for m in members if m.get('default')),members[0])
        elif len(items)>1: choice=next((m for m in members if m.get('default')),members[0])
        if self.ensure_tools(): self.start_one(choice)

    def install_apk(self):
        if not self.ensure_tools(): return
        items=self.selected_instances()
        if not items: messagebox.showinfo('提示','先勾选一个或多个目标实例'); return
        apk=filedialog.askopenfilename(title='选择 APK 文件',filetypes=[('Android 安装包','*.apk')])
        if not apk:return
        win=tk.Toplevel(self); win.title('批量安装任务'); win.geometry('620x420'); win.transient(self)
        ttk.Label(win,text=f'APK：{Path(apk).name}').pack(anchor='w',padx=12,pady=(12,4))
        ttk.Label(win,text=f'目标实例：{len(items)} 个').pack(anchor='w',padx=12)
        progress=ttk.Progressbar(win,maximum=len(items),mode='determinate')
        progress.pack(fill='x',padx=12,pady=10)
        status=tk.StringVar(value='等待开始…')
        ttk.Label(win,textvariable=status).pack(anchor='w',padx=12)
        results=tk.Text(win,height=15,wrap='word',state='disabled')
        results.pack(fill='both',expand=True,padx=12,pady=8)
        report=[]
        def append_result(line):
            results.configure(state='normal'); results.insert('end',line+'\n'); results.see('end'); results.configure(state='disabled')
        def worker():
            for index,x in enumerate(items,1):
                serial=self.serial_for_avd(x['avd'])
                if not serial:
                    outcome='跳过：实例未运行'
                    detail='目标模拟器未运行'
                    ok=False
                else:
                    c,out=run_cmd([self.adb,'-s',serial,'install','-r',apk],timeout=240)
                    ok=(c==0 and 'Success' in out)
                    outcome='安装成功' if ok else '安装失败'
                    detail=out.strip().replace('\r',' ') [-600:]
                report.append({'instance':x['name'],'avd':x['avd'],'result':outcome,'detail':detail})
                line=f'[{index}/{len(items)}] {x["name"]}：{outcome}'+(f'（{detail}）' if not ok else '')
                self.after(0,lambda m=line:append_result(m))
                self.after(0,lambda i=index,n=len(items): (progress.configure(value=i),status.set(f'正在处理：{i}/{n}')))
                self.after(0,lambda m=line:self.log_msg(m))
            # Save a UTF-8 CSV report for later support/debugging.
            import csv as _csv
            report_path=ROOT/(f"APK安装报告_{time.strftime('%Y%m%d_%H%M%S')}.csv")
            try:
                with report_path.open('w',encoding='utf-8-sig',newline='') as f:
                    writer=_csv.DictWriter(f,fieldnames=['instance','avd','result','detail'])
                    writer.writeheader(); writer.writerows(report)
                final=f'任务结束：成功 {sum(r["result"]=="安装成功" for r in report)}，失败 {sum(r["result"]=="安装失败" for r in report)}，跳过 {sum(r["result"].startswith("跳过") for r in report)}。报告：{report_path}'
            except Exception as e:
                final=f'任务结束，但报告保存失败：{e}'
            self.after(0,lambda:status.set(final))
            self.after(0,lambda:self.log_msg(final))
        threading.Thread(target=worker,daemon=True).start()
        self.log_msg(f'开始批量安装 APK：{len(items)} 个目标实例')

    def avd_home(self):
        configured=os.environ.get('ANDROID_AVD_HOME')
        if configured: return Path(configured)
        user=os.environ.get('ANDROID_USER_HOME')
        if user: return Path(user)/'avd'
        return Path.home()/'.android'/'avd'

    def backup_instance(self):
        items=self.selected_instances()
        if len(items)!=1:
            messagebox.showinfo('提示','请选择一个实例进行备份'); return
        inst=items[0]
        if inst['avd'] in self.running_avds():
            messagebox.showwarning('请先关闭实例','为避免备份不完整，请先关闭该模拟器。'); return
        home=self.avd_home()
        avd_dir=home/(inst['avd']+'.avd')
        ini=home/(inst['avd']+'.ini')
        if not avd_dir.is_dir():
            messagebox.showerror('备份失败',f'找不到 AVD 数据目录：{avd_dir}'); return
        target=filedialog.asksaveasfilename(title='保存实例备份',defaultextension='.zip',
            initialfile=f'{inst["name"]}_{time.strftime("%Y%m%d_%H%M%S")}.avdbackup',
            filetypes=[('安卓实例备份','*.avdbackup'),('ZIP 文件','*.zip')])
        if not target:return
        def worker():
            try:
                with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED,allowZip64=True) as z:
                    for f in avd_dir.rglob('*'):
                        if f.is_file():
                            z.write(f,Path('avd')/avd_dir.name/f.relative_to(avd_dir))
                    if ini.is_file(): z.write(ini,Path('ini')/ini.name)
                    meta={'name':inst['name'],'avd':inst['avd'],'group':inst['group'],
                          'created':time.strftime('%Y-%m-%d %H:%M:%S'),
                          'note':'离线 AVD 文件备份；不保证第三方应用登录态/服务端会话可迁移。'}
                    z.writestr('backup.json',json.dumps(meta,ensure_ascii=False,indent=2))
                self.after(0,lambda:self.log_msg(f'实例备份完成：{target}'))
                self.after(0,lambda:messagebox.showinfo('备份完成','实例文件已备份。请妥善保存备份文件。第三方应用登录状态不保证可恢复。'))
            except Exception as e:
                self.after(0,lambda:self.log_msg(f'备份失败：{e}'))
                self.after(0,lambda:messagebox.showerror('备份失败',str(e)))
        threading.Thread(target=worker,daemon=True).start()
        self.log_msg(f'开始备份实例：{inst["name"]}')

    def restore_instance(self):
        items=self.selected_instances()
        if len(items)!=1:
            messagebox.showinfo('提示','请选择一个目标实例进行恢复'); return
        inst=items[0]
        if inst['avd'] in self.running_avds():
            messagebox.showwarning('请先关闭实例','恢复前必须关闭目标模拟器。'); return
        source=filedialog.askopenfilename(title='选择实例备份文件',
            filetypes=[('安卓实例备份','*.avdbackup *.zip'),('所有文件','*.*')])
        if not source:return
        if not messagebox.askyesno('确认恢复',
            f'恢复将覆盖目标实例 {inst["name"]} 的当前 AVD 文件。建议先备份现状。是否继续？'):
            return
        home=self.avd_home(); avd_dir=home/(inst['avd']+'.avd'); ini=home/(inst['avd']+'.ini')
        def worker():
            temp=Path(tempfile.mkdtemp(prefix='mb_restore_'))
            try:
                with zipfile.ZipFile(source,'r') as z:
                    bad=z.testzip()
                    if bad: raise ValueError(f'备份压缩包损坏：{bad}')
                    names=z.namelist()
                    expected_prefix='avd/'
                    if not any(n.startswith(expected_prefix) for n in names) or 'backup.json' not in names:
                        raise ValueError('不是有效的安卓多开管家实例备份文件')
                    for name in names:
                        dest=(temp/name).resolve()
                        if temp.resolve() not in dest.parents and dest != temp.resolve():
                            raise ValueError('备份文件包含非法路径，已拒绝恢复')
                    z.extractall(temp)
                source_avd=next((temp/n for n in names if n.startswith('avd/') and n.endswith('.avd/config.ini')),None)
                if source_avd is None: raise ValueError('备份中缺少 AVD config.ini')
                extracted_avd=source_avd.parent
                staged=home/(inst['avd']+'.avd.restore_tmp')
                if staged.exists(): shutil.rmtree(staged)
                shutil.copytree(extracted_avd,staged)
                config_file=staged/'config.ini'
                if config_file.is_file():
                    config_text=config_file.read_text(encoding='utf-8',errors='replace')
                    config_text=re.sub(r'(?m)^AvdId=.*$',f'AvdId={inst["avd"]}',config_text)
                    config_text=re.sub(r'(?m)^avd\.ini\.displayname=.*$',f'avd.ini.displayname={inst["name"]}',config_text)
                    config_file.write_text(config_text,encoding='utf-8')
                if avd_dir.exists(): shutil.rmtree(avd_dir)
                staged.rename(avd_dir)
                ini_source=next((temp/n for n in names if n.startswith('ini/') and n.endswith('.ini')),None)
                if ini_source:
                    # Keep the destination AVD identity and path, not the source machine's absolute path.
                    ini.write_text(f'path={avd_dir}\\n',encoding='utf-8')
                self.after(0,lambda:self.log_msg(f'实例恢复完成：{inst["name"]}'))
                self.after(0,lambda:messagebox.showinfo('恢复完成','AVD 文件已恢复。启动验证前请确认系统镜像仍安装。第三方应用登录状态可能需要重新登录。'))
            except Exception as e:
                self.after(0,lambda:self.log_msg(f'恢复失败：{e}'))
                self.after(0,lambda:messagebox.showerror('恢复失败',str(e)))
            finally:
                shutil.rmtree(temp,ignore_errors=True)
        threading.Thread(target=worker,daemon=True).start()
        self.log_msg(f'开始恢复到实例：{inst["name"]}')

    def backup_instance(self):
        if not self.ensure_tools(): return
        items=self.selected_instances()
        if len(items)!=1:
            messagebox.showinfo('提示','请选择一个实例进行备份'); return
        inst=items[0]
        if inst['avd'] in self.running_avds():
            messagebox.showwarning('请先关闭实例','为避免备份数据不一致，请先关闭目标模拟器。'); return
        avd_home=Path(os.environ.get('ANDROID_AVD_HOME', str(Path.home()/'.android'/'avd')))
        avd_dir=avd_home/(inst['avd']+'.avd')
        ini=avd_home/(inst['avd']+'.ini')
        if not avd_dir.exists():
            messagebox.showerror('找不到实例数据',f'未找到 AVD 目录：{avd_dir}'); return
        dest=filedialog.askdirectory(title='选择备份保存目录')
        if not dest:return
        target=Path(dest)/(f"{inst['name']}_{inst['avd']}_{time.strftime('%Y%m%d_%H%M%S')}.zip")
        try:
            import zipfile as _zipfile
            with _zipfile.ZipFile(target,'w',_zipfile.ZIP_DEFLATED,allowZip64=True) as zf:
                for file in avd_dir.rglob('*'):
                    if file.is_file():
                        zf.write(file,Path('avd')/file.relative_to(avd_dir))
                if ini.exists(): zf.write(ini,'avd.ini')
                metadata={'name':inst['name'],'avd':inst['avd'],'group':inst['group'],
                          'default':inst.get('default',False),'proxy':inst.get('proxy',{})}
                zf.writestr('multibox_instance.json',json.dumps(metadata,ensure_ascii=False,indent=2))
            self.log_msg(f'实例备份完成：{target}')
            messagebox.showinfo('备份完成',f'备份文件已保存：\n{target}\n\n提示：部分 Android 应用可能因 Android Keystore、账号安全策略或设备绑定，恢复后仍需重新登录。')
        except Exception as e:
            messagebox.showerror('备份失败',str(e))

    def restore_instance(self):
        if not self.avdmanager:
            messagebox.showerror('缺少 Android SDK','未找到 avdmanager'); return
        archive=filedialog.askopenfilename(title='选择安卓多开管家备份 ZIP',filetypes=[('备份文件','*.zip')])
        if not archive:return
        try:
            import zipfile as _zipfile
            with _zipfile.ZipFile(archive,'r') as zf:
                bad=zf.testzip()
                if bad: raise ValueError(f'备份压缩包校验失败：{bad}')
                names=set(zf.namelist())
                if 'multibox_instance.json' not in names or not any(n.startswith('avd/') for n in names):
                    raise ValueError('这不是有效的安卓多开管家实例备份')
                meta=json.loads(zf.read('multibox_instance.json').decode('utf-8'))
                original=str(meta.get('avd',''))
                if not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}',original):
                    raise ValueError('备份中的 AVD 名称不合法')
                suggested='MB_Restore_'+uuid.uuid4().hex[:6]
                new_name=simpledialog.askstring('恢复实例','请输入恢复后的新实例名称：',initialvalue=suggested,parent=self)
                if not new_name:return
                avd='MB_'+re.sub(r'[^A-Za-z0-9_-]','_',new_name.strip())+'_'+uuid.uuid4().hex[:4]
                avd_home=Path(os.environ.get('ANDROID_AVD_HOME', str(Path.home()/'.android'/'avd')))
                avd_home.mkdir(parents=True,exist_ok=True)
                avd_dir=avd_home/(avd+'.avd')
                if avd_dir.exists(): raise FileExistsError(f'目标 AVD 已存在：{avd_dir}')
                temp=avd_home/(avd+'.restore_tmp')
                temp.mkdir()
                for member in zf.infolist():
                    if not member.filename.startswith('avd/') or member.is_dir(): continue
                    rel=Path(member.filename[4:])
                    if rel.is_absolute() or '..' in rel.parts: raise ValueError('备份文件包含非法路径')
                    dest=temp/rel
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    dest.write_bytes(zf.read(member))
                # Replace AVD name in config metadata.
                config=temp/'config.ini'
                if config.exists():
                    raw=config.read_text(encoding='utf-8',errors='replace')
                    raw=re.sub(r'(?m)^avd\.ini\.displayname=.*$',f'avd.ini.displayname={new_name.strip()}',raw)
                    config.write_text(raw,encoding='utf-8')
                temp.rename(avd_dir)
                ini=avd_home/(avd+'.ini')
                ini.write_text(f'avd.ini.encoding=UTF-8\npath={avd_dir}\npath.rel=avd/{avd}.avd\n',encoding='utf-8')
                used={x['group'] for x in self.data['instances']}
                group=next((g for g in sorted(used) if len(self.get_group_members(g))<5),None)
                if group is None: group=max(used,default=0)+1
                self.data['instances'].append({'id':uuid.uuid4().hex,'name':new_name.strip(),'avd':avd,'group':group,
                    'default':len(self.get_group_members(group))==0,
                    'proxy':{'enabled':False,'type':'HTTP','host':'','port':'','username':'','password':''}})
                self.save_config(); self.refresh_all()
                self.log_msg(f'实例恢复完成：{new_name}（{avd}）')
                messagebox.showinfo('恢复完成','实例文件已恢复并登记。首次启动请检查模拟器是否能正常启动；部分应用可能要求重新登录。')
        except Exception as e:
            messagebox.showerror('恢复失败',str(e))

    def configure_proxy(self):
        items=self.selected_instances()
        if len(items)!=1:
            messagebox.showinfo('提示','请选择一个实例后配置代理'); return
        inst=items[0]
        if inst['avd'] in self.running_avds():
            messagebox.showwarning('请先关闭实例','代理参数在启动模拟器时应用，请先关闭该实例再修改。'); return
        old=inst.setdefault('proxy', {'enabled':False,'type':'HTTP','host':'','port':'','username':'','password':''})
        win=tk.Toplevel(self); win.title('实例代理设置'); win.resizable(False,False); win.transient(self); win.grab_set()
        frm=ttk.Frame(win,padding=16); frm.pack(fill='both',expand=True)
        enabled=tk.BooleanVar(value=bool(old.get('enabled')))
        ptype=tk.StringVar(value=old.get('type','HTTP'))
        host=tk.StringVar(value=old.get('host','')); port=tk.StringVar(value=str(old.get('port','')))
        username=tk.StringVar(value=old.get('username','')); password=tk.StringVar(value=old.get('password',''))
        ttk.Checkbutton(frm,text='启动此实例时启用代理',variable=enabled).grid(row=0,column=0,columnspan=2,sticky='w',pady=5)
        ttk.Label(frm,text='代理协议').grid(row=1,column=0,sticky='w',pady=5)
        ttk.Combobox(frm,textvariable=ptype,values=['HTTP','SOCKS5'],state='readonly',width=18).grid(row=1,column=1,sticky='w')
        ttk.Label(frm,text='服务器地址/IP').grid(row=2,column=0,sticky='w',pady=5); ttk.Entry(frm,textvariable=host,width=30).grid(row=2,column=1)
        ttk.Label(frm,text='端口').grid(row=3,column=0,sticky='w',pady=5); ttk.Entry(frm,textvariable=port,width=30).grid(row=3,column=1)
        ttk.Label(frm,text='用户名（预留）').grid(row=4,column=0,sticky='w',pady=5); ttk.Entry(frm,textvariable=username,width=30).grid(row=4,column=1)
        ttk.Label(frm,text='密码（预留）').grid(row=5,column=0,sticky='w',pady=5); ttk.Entry(frm,textvariable=password,width=30,show='*').grid(row=5,column=1)
        note='重要：当前只实现 Emulator 启动参数级 HTTP 代理。账号密码认证、SOCKS5 转发、UDP、DNS/IPv6 防泄漏、代理断线 Fail-Closed 均未实现。不能视为全流量代理隔离。'
        ttk.Label(frm,text=note,foreground='#a33',wraplength=430).grid(row=6,column=0,columnspan=2,sticky='w',pady=10)
        def save():
            if enabled.get():
                if not host.get().strip() or not port.get().strip().isdigit() or not (1 <= int(port.get()) <= 65535):
                    messagebox.showerror('配置错误','请输入有效服务器地址和 1-65535 端口。',parent=win); return
                if ptype.get()!='HTTP':
                    messagebox.showwarning('暂不支持','当前版本尚未实现 SOCKS5 代理，不能保存为启用状态。',parent=win); return
            inst['proxy']={'enabled':enabled.get(),'type':ptype.get(),'host':host.get().strip(),'port':port.get().strip(),'username':username.get(),'password':password.get()}
            self.save_config(); self.refresh_all(); self.log_msg(f"已更新 {inst['name']} 的代理设置（HTTP 启动参数模式）"); win.destroy()
        ttk.Button(frm,text='保存设置',command=save).grid(row=7,column=0,columnspan=2,pady=8)

    def test_proxy_endpoint(self):
        items=self.selected_instances()
        if len(items)!=1:
            messagebox.showinfo('提示','请选择一个实例后测试代理'); return
        proxy=items[0].get('proxy',{})
        host=str(proxy.get('host','')).strip()
        port=str(proxy.get('port','')).strip()
        if not host or not port.isdigit() or not (1 <= int(port) <= 65535):
            messagebox.showwarning('代理配置不完整','请先配置有效的代理服务器地址和端口。'); return
        def worker():
            started=time.time()
            try:
                with socket.create_connection((host,int(port)),timeout=5):
                    elapsed=round((time.time()-started)*1000)
                result=f"代理服务器 TCP 端口可连接：{host}:{port}，耗时 {elapsed} ms。此测试只验证 TCP 端口可达，不代表代理认证成功、出口 IP 正确，也不代表 UDP/DNS/IPv6 或全流量防泄漏通过。"
                self.after(0,lambda:self.log_msg(result))
                self.after(0,lambda:messagebox.showinfo('代理端口测试',result))
            except Exception as e:
                result=f"代理服务器 TCP 端口连接失败：{host}:{port}；{e}"
                self.after(0,lambda:self.log_msg(result))
                self.after(0,lambda:messagebox.showerror('代理端口测试',result))
        threading.Thread(target=worker,daemon=True).start()
        self.log_msg(f"正在测试 {host}:{port} 的 TCP 端口可达性…")

    def manage_apps(self):
        if not self.ensure_tools(): return
        items=self.selected_instances()
        if len(items)!=1:
            messagebox.showinfo('提示','请选择一个正在运行的实例进行应用管理'); return
        inst=items[0]; serial=self.serial_for_avd(inst['avd'])
        if not serial:
            messagebox.showwarning('实例未运行','请先启动目标实例'); return
        code,out=run_cmd([self.adb,'-s',serial,'shell','pm','list','packages','-3'],timeout=30)
        if code!=0:
            messagebox.showerror('读取失败',out); return
        packages=sorted(set(line.replace('package:','',1).strip() for line in out.splitlines() if line.startswith('package:')))
        win=tk.Toplevel(self); win.title(f'{inst["name"]} - 应用管理'); win.geometry('560x500'); win.transient(self)
        ttk.Label(win,text=f'已读取 {len(packages)} 个第三方应用。选择应用后可卸载。',padding=10).pack(anchor='w')
        lb=tk.Listbox(win,selectmode='extended',font=('Consolas',10)); lb.pack(fill='both',expand=True,padx=10,pady=5)
        for package in packages: lb.insert('end',package)
        def uninstall():
            selected=[lb.get(i) for i in lb.curselection()]
            if not selected:
                messagebox.showinfo('提示','请先选择要卸载的应用',parent=win); return
            if not messagebox.askyesno('确认卸载','确定卸载以下应用？\n'+'\n'.join(selected),parent=win): return
            for package in selected:
                c,msg=run_cmd([self.adb,'-s',serial,'uninstall',package],timeout=90)
                self.log_msg(f"{'卸载成功' if c==0 and 'Success' in msg else '卸载结果待确认'}：{package} {msg.strip()[-180:]}")
            messagebox.showinfo('处理完成','卸载命令已执行，请查看主窗口日志。',parent=win)
            win.destroy()
        ttk.Button(win,text='卸载所选应用',command=uninstall).pack(pady=10)

    def import_contacts(self):
        if not self.ensure_tools(): return
        items=self.selected_instances()
        if not items: messagebox.showinfo('提示','先选择需要导入通讯录的实例（可多选）'); return
        path=filedialog.askopenfilename(title='选择通讯录文件',filetypes=[('通讯录文件','*.csv *.vcf'),('CSV 文件','*.csv'),('VCF 文件','*.vcf')])
        if not path:return
        try: people=load_contacts(path)
        except Exception as e: messagebox.showerror('读取失败',str(e)); return
        if not people: messagebox.showwarning('没有联系人','没有读取到有效电话号码。CSV 请包含 phone/电话/手机号 列；VCF 请包含 TEL 字段。'); return
        win=tk.Toplevel(self); win.title('通讯录导入预览'); win.geometry('620x450'); win.transient(self)
        ttk.Label(win,text=f'识别到 {len(people)} 个不重复号码，将导入 {len(items)} 个实例。').pack(anchor='w',padx=12,pady=10)
        box=tk.Text(win,height=16); box.pack(fill='both',expand=True,padx=12); box.insert('end','姓名\t电话号码\n'+'-'*55+'\n'+'\n'.join(f"{p['name']}\t{p['phone']}" for p in people[:200])); box.configure(state='disabled')
        ttk.Label(win,text='说明：文件会转换为 VCF 并推送到模拟器，随后打开 Android 联系人导入界面；请在模拟器内确认导入。').pack(anchor='w',padx=12,pady=8)
        def go():
            vcf=make_vcard(people); local=CONTACTS/(uuid.uuid4().hex+'.vcf'); local.write_text(vcf,encoding='utf-8')
            def worker():
                for x in items:
                    serial=self.serial_for_avd(x['avd'])
                    if not serial: self.after(0,lambda n=x['name']:self.log_msg(f'{n} 未运行，跳过通讯录导入')); continue
                    remote='/sdcard/Download/AndroidMultiBox-contacts.vcf'
                    c,out=run_cmd([self.adb,'-s',serial,'shell','mkdir','-p','/sdcard/Download'],timeout=10)
                    c,out=run_cmd([self.adb,'-s',serial,'push',str(local),remote],timeout=60)
                    if c==0:
                        c2,out2=run_cmd([self.adb,'-s',serial,'shell','am','start','-a','android.intent.action.VIEW','-d','file://'+remote,'-t','text/x-vcard'],timeout=20)
                        msg=f"{x['name']}：文件已推送；请在模拟器确认联系人导入。" if c2==0 else f"{x['name']}：文件已推送，但无法自动打开导入界面，请到 Download 目录打开 VCF。"
                    else: msg=f"{x['name']}：推送失败 {out.strip()}"
                    self.after(0,lambda m=msg:self.log_msg(m))
                self.after(0,lambda:self.log_msg(f'通讯录文件已保存在本机：{local}'))
            threading.Thread(target=worker,daemon=True).start(); win.destroy()
        ttk.Button(win,text='确认并导入',command=go).pack(pady=10)

    def check_environment(self):
        lines=[]
        for name,path in [('ADB',self.adb),('Emulator',self.emulator),('AVD Manager',self.avdmanager)]: lines.append(f'{name}: {path or "未找到"}')
        if self.adb:
            c,out=run_cmd([self.adb,'version'],timeout=10); lines.append('\n'+out.strip())
        if self.avdmanager:
            c,out=run_cmd([self.avdmanager,'list','avd'],timeout=20); lines.append('\n已创建的 AVD：\n'+out[-3000:])
        messagebox.showinfo('环境检测','\n'.join(lines))

    def export_diagnostics(self):
        """导出排障信息，不包含代理密码或通讯录内容。"""
        lines = [f"应用：{APP_NAME}", f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
                 f"系统：{sys.platform}", f"Python：{sys.version.split()[0]}",
                 f"配置目录：{ROOT}", f"ADB：{self.adb or '未找到'}",
                 f"Emulator：{self.emulator or '未找到'}", f"AVD Manager：{self.avdmanager or '未找到'}", "", "实例登记："]
        for inst in self.data.get('instances', []):
            p=inst.get('proxy', {})
            lines.append(f"- {inst.get('name')} | AVD={inst.get('avd')} | group={inst.get('group')} | proxy_enabled={bool(p.get('enabled'))} | type={p.get('type','HTTP')} | host={p.get('host','')} | port={p.get('port','')}")
        for label, tool, args in [("ADB 版本",self.adb,["version"]),("ADB 设备",self.adb,["devices","-l"]),("AVD 列表",self.avdmanager,["list","avd"])]:
            lines += ["",label+"："]
            if tool:
                code,out=run_cmd([tool]+args,timeout=25); lines.append(out.strip() or f"命令退出码：{code}")
            else: lines.append("工具未找到")
        lines += ["","代理能力边界：当前仅支持 Emulator 启动参数级 HTTP 代理。",
                  "未实现 SOCKS5、代理账号密码认证、UDP 转发、DNS/IPv6 防泄漏及代理断线 Fail-Closed。",
                  "本报告不包含代理用户名、代理密码或通讯录内容。"]
        dest=filedialog.asksaveasfilename(title="保存诊断报告",defaultextension=".txt",initialfile=f"AndroidMultiBox诊断_{time.strftime('%Y%m%d_%H%M%S')}.txt",filetypes=[("文本报告","*.txt")])
        if not dest: return
        try:
            Path(dest).write_text("\n".join(lines),encoding="utf-8")
            self.log_msg(f"已导出诊断报告：{dest}")
            messagebox.showinfo("导出完成","报告已保存，不含代理账号密码或通讯录内容。")
        except Exception as exc: messagebox.showerror("导出失败",str(exc))

    def show_help(self):
        messagebox.showinfo('使用说明','1. 安装 Android Studio，打开 SDK Manager，安装 Android Emulator、Android SDK Platform-tools、Android SDK Command-line Tools。\n2. 设置 ANDROID_SDK_ROOT 指向 Android SDK 目录。\n3. 用 SDK Manager 安装 Android 系统镜像（默认建议 API 35 Google APIs x86_64）。\n4. 创建实例后，选中实例启动。\n5. 批量安装 APK / 导入通讯录前，目标模拟器必须处于运行状态。批量安装会生成 CSV 结果报告，保存在本机 AndroidMultiBox 数据目录。\n\n代理说明：当前仅实现 Android Emulator 启动参数级 HTTP 代理（不支持账号密码认证），并增加代理服务器 TCP 端口可达性测试。端口可达不等于代理实际可用。SOCKS5、UDP、DNS/IPv6 防泄漏、代理断线 Fail-Closed 尚未实现。请勿将其视为全流量代理隔离或安全防泄漏版本。')


def main():
    app=MultiBoxApp(); app.mainloop()
if __name__=='__main__': main()
