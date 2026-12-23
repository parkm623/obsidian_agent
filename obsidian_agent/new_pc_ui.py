"""One review screen for Google Drive, local folders, note transfer and client setup."""
import os
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import filedialog, ttk

from obsidian_agent.new_pc import Selection


def _browse(parent, variable):
    path = filedialog.askdirectory(parent=parent, title='이 PC의 폴더 선택', mustexist=True)
    if path:
        variable.set(path)


def _directory(parent, row, var):
    ttk.Entry(parent, textvariable=var, width=28).grid(row=row,column=1,sticky='ew',padx=8,pady=5)
    ttk.Button(parent, text='찾기', width=6, command=lambda: _browse(parent, var)).grid(row=row,column=2)


def _name(value):
    return {'codex':'Codex', 'claude':'Claude Desktop'}.get(value, value)


class Review(ttk.Frame):
    """Render values only. Remote names are labels, never paths or callback identifiers."""
    def __init__(self, parent, session, preview, roots):
        super().__init__(parent)
        self.columnconfigure(1, weight=1)
        public = getattr(session, 'public', False)
        first = preview.get('first_run', False)
        default = 'Obsidian Agent Public Vault' if public else 'Obsidian Agent Vault'
        self.vault = tk.StringVar(self, str(session.home / default))
        self.notes, self.roots, self.clients = {}, {}, {}
        ttk.Label(self,text='새 보관함',style='Section.TLabel').grid(row=0,column=0,sticky='w')
        _directory(self,0,self.vault)
        intro = (f"프로젝트 {len(preview['projects'])}개     그룹 {preview['groups']}개     "
                 f"고정 번호 {preview['numbers']}개     ·     기존 대화와 설정은 함께 복원합니다.")
        if first:
            intro = '이 계정의 Google Drive에 비공개 동기화 폴더와 ZIP 백업 폴더를 준비합니다.'
        ttk.Label(self,text=intro,style='Muted.TLabel',wraplength=630).grid(row=1,column=0,columnspan=4,sticky='w',pady=(5,19))
        for col, label in [(0,'프로젝트'), (1,'이 PC의 개발 폴더'), (3,'노트 동기화')]:
            ttk.Label(self,text=label,style='Section.TLabel').grid(row=2,column=col,sticky='w',padx=4)
        numbers = preview['project_numbers']
        row = 3
        for pid, project in sorted(preview['projects'].items(),key=lambda item: numbers.get(item[0],10**9)):
            label = '첫 프로젝트 (선택)' if first else f"{numbers.get(pid,'–')}   {project['project_name']}"
            ttk.Label(self,text=label,wraplength=200).grid(row=row,column=0,sticky='w',pady=6)
            if project['enabled'] and set(project['clients']) <= {'codex','claude'}:
                self.roots[pid] = tk.StringVar(self, str(roots.get(pid, '')))
                _directory(self,row,self.roots[pid])
            else:
                ttk.Label(self,text='대화 전용' if project['enabled'] else '중지됨',
                          style='Muted.TLabel').grid(row=row,column=1,sticky='w',padx=8)
            if project['enabled']:
                self.notes[pid] = tk.BooleanVar(self,pid in preview['note_projects'])
                ttk.Checkbutton(self,variable=self.notes[pid]).grid(row=row,column=3,padx=16)
            row += 1
        def hint(text):
            nonlocal row
            ttk.Label(self,text=text,wraplength=630,style='Muted.TLabel',justify='left').grid(
                row=row,column=0,columnspan=4,pady=(8,12),sticky='w')
            row += 1
        if first:
            hint('개발 폴더를 선택하면 해당 프로젝트를 등록합니다. 비워 두면 나중에 AI에게 “이 프로젝트를 옵시디언에 등록해 줘”라고 요청할 수 있습니다.')
            hint('개발 폴더의 파일은 수집하지 않습니다. 노트 동기화를 켜면 보관함의 해당 프로젝트 노트, 개인 메모와 첨부파일도 전송합니다.')
        else:
            hint('개발 폴더가 비어 있어도 대화와 설정은 복원됩니다. 폴더를 연결하면 해당 작업에서 이전 대화를 참조할 수 있습니다.')
            hint('Drive에 노트 이력이 있는 프로젝트를 미리 선택했습니다. 선택한 프로젝트의 일반 노트·내 메모·첨부파일을 복원하고 이후 변경을 양방향으로 전송합니다.')
        if public:
            hint('확인하면 등록한 프로젝트의 대화 원문·설정·그룹·고정 번호를 사용 중에 Drive로 자동 동기화합니다. 변경된 프로젝트는 이 PC에서 하루 최대 한 번 ZIP으로도 보관합니다.')
        ttk.Separator(self).grid(row=row,column=0,columnspan=4,sticky='ew',pady=7)
        heading = ttk.Frame(self)
        heading.grid(row=row+1,column=0,columnspan=4,sticky='ew',pady=6)
        ttk.Label(heading,text='MCP 연결 설정',style='Section.TLabel').pack(side='left',padx=(0,14))
        for name in session.targets:
            self.clients[name] = tk.BooleanVar(self, True)
            ttk.Checkbutton(heading,text=_name(name),variable=self.clients[name]).pack(side='left',padx=8)
        self.hooks = tk.BooleanVar(self,True)
        ttk.Checkbutton(self,text='연결한 개발 폴더에 자동 저장 훅 설치 (Codex · Claude Code)',
                        variable=self.hooks).grid(row=row+2,column=0,columnspan=4,sticky='w')
        row += 3
        hint('MCP와 자동 저장 훅은 이 PC에만 설정합니다. 기존 설정과 충돌하면 덮어쓰지 않습니다. 예약 작업은 추가하지 않습니다.')

    def read(self):
        if not self.vault.get().strip():
            raise ValueError('Choose a vault')
        return Selection(Path(self.vault.get().strip()),
                         {pid:Path(v.get().strip()) for pid,v in self.roots.items() if v.get().strip()},
                         [pid for pid,v in self.notes.items() if v.get()],
                         [name for name,v in self.clients.items() if v.get()], self.hooks.get())


def summary(report):
    apps = report['clients']
    lines = [f"프로젝트 {report['projects']}개   ·   대화 기록 {report['records']:,}건   ·   노트와 첨부 {report['notes']}건",
             f"그룹 {report['groups']}개   ·   고정 번호 {report['numbers']}개   ·   검증한 링크 {report['links']:,}개"]
    if apps['installed']:
        lines.append('MCP 설정 완료   ' + ', '.join(map(_name,apps['installed'])))
    if apps['hooks']:
        lines.append(f"자동 저장 훅 설정   {len(apps['hooks'])}개 프로젝트")
    if report.get('status') == 'created':
        if not report['projects']:
            lines.append('AI에게 프로젝트 등록을 요청하면 자동 저장과 동기화를 시작합니다.')
        elif report.get('initial_sync') != 'synced':
            lines.append('첫 동기화 대기 중   AI에게 Drive 동기화 상태 확인을 요청하세요.')
    if not report['panel']:
        lines.append('확인 필요   MCP에서 프로젝트 관리 노트 생성을 요청하세요.')
    for key, reason in apps['errors'].items():
        target = '자동 저장 훅 ' + key.split(':')[-1] if key.startswith('hook:') else _name(key)
        lines.append(f'확인 필요   {target} 설정을 점검하세요. ({reason})')
    return '\n'.join(lines)


class Wizard:
    def __init__(self, root, session):
        self.session, self.root = session, root
        self.public = getattr(session, 'public', False)
        self.events = Queue()
        self.busy = False
        self.code = 0
        self.folders = []
        root.title('Obsidian Agent  ·  새 PC 설정')
        root.geometry(f"{min(root.winfo_screenwidth()-60,800)}x{min(root.winfo_screenheight()-100,730)}")
        root.minsize(550,410)
        root.protocol('WM_DELETE_WINDOW',self.close)
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('.',font=('맑은 고딕',10),background='#f6f7fb',foreground='#162037')
        style.configure('TButton',padding=(8,5))
        style.configure('Accent.TButton',background='#4855ad',foreground='white',padding=(16,9))
        style.map('Accent.TButton',background=[('active','#2e3885')])
        style.configure('Title.TLabel',font=('맑은 고딕',18,'bold'))
        style.configure('Section.TLabel',font=('맑은 고딕',10,'bold'))
        style.configure('Muted.TLabel',foreground='#45546c')
        style.configure('Error.TLabel',foreground='#932832')
        style.configure('TEntry',padding=4,fieldbackground='white')
        self.outer = ttk.Frame(root,padding=(24,20))
        self.outer.pack(fill='both',expand=True)
        self.title = ttk.Label(self.outer,style='Title.TLabel')
        self.title.pack(anchor='w',pady=(0,14))
        self.actions = ttk.Frame(self.outer)
        self.actions.pack(side='bottom',fill='x',pady=(0,3))
        self.error = ttk.Label(self.outer,style='Error.TLabel',wraplength=680)
        self.error.pack(side='bottom',anchor='w',pady=6)
        self.main = ttk.Frame(self.outer)
        self.main.pack(fill='both',expand=True)
        root.after(80,self.poll)
        root.after(100,self.start)

    def close(self):
        if self.busy:
            self.error.configure(text='작업이 끝날 때까지 기다려 주세요. 로그인은 브라우저에서 취소할 수 있습니다.')
        else:
            self.root.destroy()

    def screen(self, title):
        self.title.configure(text=title)
        self.error.configure(text='')
        for area in (self.main,self.actions):
            for child in area.winfo_children():
                child.destroy()

    def action(self,label,func):
        ttk.Button(self.actions,text=label,style='Accent.TButton',command=func).pack(side='right',padx=(8,0))

    def work(self,title,description,func,callback):
        self.screen(title)
        self.busy = True
        self.callback = callback
        self.phase = title
        self.status = ttk.Label(self.main,text=description,wraplength=640)
        self.status.pack(anchor='w',pady=18)
        bar = ttk.Progressbar(self.main,mode='indeterminate')
        bar.pack(fill='x')
        bar.start(18)
        def run():
            try:
                self.events.put(('done',func()))
            except Exception as exc:
                # Do not show OAuth responses, credential paths, conversation data or tracebacks.
                self.events.put(('error',str(exc)))
        Thread(target=run,daemon=False).start()

    def poll(self):
        try:
            while True:
                event, value = self.events.get_nowait()
                if event == 'info':
                    self.status.configure(text=value)
                else:
                    self.busy = False
                    if event == 'error':
                        self.failure(value)
                    else:
                        self.callback(value)
        except Empty:
            pass
        self.root.after(90,self.poll)

    def failure(self,message):
        self.screen('복원 후 로컬 설정 확인 필요' if self.session.published else '설정을 완료하지 못했습니다')
        self.code = 1
        if self.session.published:
            tip = '보관함은 복원했습니다. MCP 설정과 자동 저장 훅을 확인하세요.'
        elif 'No private sync folder' in message:
            tip = '비공개 동기화 폴더가 없습니다. 기존 PC와 같은 Google 계정 및 전용 설치 파일을 사용해 주세요.'
        elif getattr(self.session, 'personal_relay', False) and self.phase == 'Google 로그인':
            tip = '기존 개인용 Google 계정과 인터넷 연결을 확인하세요. 인증 중계에 문제가 있다면 잠시 후 CMD를 다시 실행하세요.'
        elif 'authorization failed' in message:
            tip = 'Google 로그인이 취소되었거나 승인이 만료됐습니다. 설치 파일을 다시 실행하세요.'
        elif 'changed' in message or 'Multiple project settings' in message:
            tip = 'Drive의 설정이나 기록이 바뀌었습니다. 기존 PC에서 동기화가 끝나면 다시 실행하세요.'
        elif 'selected notes' in message:
            tip = '노트에 충돌이 있거나 일부를 확인하지 못했습니다. 기존 PC에서 노트 동기화 상태를 확인하세요.'
        elif 'Existing archives' in message:
            tip = '기존 ZIP 백업이 있습니다. 새 보관함을 사용하기 전에 백업 복구 상태를 확인하세요.'
        elif self.public:
            tip = '인터넷 연결과 Drive 폴더 소유권 및 공유 상태, 새 보관함의 쓰기 권한을 확인하세요.'
        else:
            tip = '인터넷 연결과 원래 PC의 Drive 동기화 상태, 새 보관함의 빈 공간과 쓰기 권한을 확인하고 다시 실행하세요.'
        ttk.Label(self.main,text=self.phase+'\n\n'+tip,wraplength=635).pack(anchor='w',pady=16)
        if len(self.folders)>1 and not self.session.published:
            self.action('폴더 다시 선택',self.pick)
        self.action('닫기',self.close)

    def start(self):
        def authenticate():
            self.session.login()
            self.events.put(('info','기존 비공개 동기화 폴더를 찾고 있습니다.'))
            return self.session.discover()
        message = ('브라우저에서 백업을 저장할 Google 계정을 선택하세요. 이전 기록을 복원하려면 기존 PC와 같은 계정을 사용하세요.'
                   if self.public else '브라우저에서 기존 PC와 같은 Google 계정으로 연결을 승인하세요.')
        if getattr(self.session, 'personal_relay', False):
            message += ' 로그인과 토큰 갱신은 전용 Cloudflare Worker를 거치고 대화와 노트는 Google Drive로 직접 전송합니다.'
        self.work('Google 로그인',message,authenticate,self.logged_in)

    def logged_in(self,folders):
        self.folders = folders
        if len(folders)==1:
            self.inspect(folders[0])
        else:
            self.pick()

    def pick(self):
        self.screen('동기화 폴더 선택')
        ttk.Label(self.main,text='같은 계정에 여러 동기화 폴더가 있습니다. 기존 PC의 폴더 ID를 선택하세요.').pack(anchor='w')
        box = ttk.Combobox(self.main,values=self.folders,state='readonly')
        box.pack(fill='x',pady=14)
        box.bind('<<ComboboxSelected>>',lambda _:self.inspect(box.get()))

    def inspect(self,folder):
        progress = lambda n: self.events.put(('info',f'Drive에서 동기화 파일 {n}개를 확인했습니다.'))
        self.work('프로젝트 확인','설정과 고정 번호를 조회하고 있습니다.',
                  lambda:self.session.inspect(folder,progress),self.review)

    def review(self,info):
        preview,roots = info
        self.first = preview.get('first_run', False)
        self.screen('Google Drive 백업과 동기화 시작' if self.first else '이 PC에 복원할 설정')
        area = tk.Canvas(self.main,bg='#f6f7fb',highlightthickness=0)
        bar = ttk.Scrollbar(self.main,command=area.yview)
        bar.pack(side='right',fill='y')
        area.configure(yscrollcommand=bar.set)
        area.pack(side='left',fill='both',expand=True)
        self.form = Review(area,self.session,preview,roots)
        slot = area.create_window(0,0,anchor='nw',window=self.form)
        self.form.bind('<Configure>',lambda _:area.configure(scrollregion=area.bbox('all')))
        area.bind('<Configure>',lambda e:area.itemconfigure(slot,width=e.width))
        area.bind_all('<MouseWheel>',lambda e:area.yview_scroll(-int(e.delta/120),'units') if area.winfo_exists() else None)
        self.action('확인하고 시작' if self.first else '확인하고 복원', self.confirm)
        ttk.Button(self.actions,text='취소',command=self.close).pack(side='right')
        if len(self.folders)>1:
            ttk.Button(self.actions,text='다른 폴더',command=self.pick).pack(side='left')

    def confirm(self):
        try:
            selection = self.form.read()
            if self.first and selection.note_projects and not selection.roots:
                self.error.configure(text='노트를 동기화하려면 첫 프로젝트의 개발 폴더를 선택하세요.')
                return
            if self.first and selection.roots and not selection.clients:
                self.error.configure(text='첫 프로젝트에 연결할 AI 앱을 하나 이상 선택하세요.')
                return
            self.session.validate(selection)
        except (OSError,ValueError):
            self.error.configure(text='새 보관함은 비어 있어야 합니다. 개발 폴더가 실제로 존재하고 서로 겹치지 않는지 확인하세요.')
            return
        self.vault = selection.vault
        self.work('Drive 연결 및 보관함 설정' if self.first else '대화와 노트 복원',
                  '비공개 폴더와 이 PC의 자동 저장 설정을 준비합니다.' if self.first else '다운로드 후 원문과 그룹, 번호, 메모의 무결성을 검증합니다.',
                  lambda:self.session.install(selection),self.finish)

    def finish(self,result):
        self.code = 0
        self.screen('새 보관함 설정 완료' if result.get('status') == 'created' else '새 보관함 복원 완료')
        ttk.Label(self.main,text=summary(result),justify='left',wraplength=630).pack(anchor='w',pady=(10,18))
        ttk.Label(self.main,text='Obsidian에서 아래 폴더를 보관함으로 열고, 사용 중인 AI 앱을 다시 시작하세요. 앱에서 권한 승인을 요청할 수 있습니다.',
                  style='Muted.TLabel',wraplength=620).pack(anchor='w')
        path = ttk.Entry(self.main)
        path.insert(0,str(self.vault))
        path.configure(state='readonly')
        path.pack(fill='x',pady=12)
        self.action('완료',self.close)
        if hasattr(os,'startfile'):
            ttk.Button(self.actions,text='보관함 폴더 열기',command=lambda:os.startfile(self.vault)).pack(side='right')


def launch(session):
    root = tk.Tk()
    app = Wizard(root,session)
    root.mainloop()
    return app.code
