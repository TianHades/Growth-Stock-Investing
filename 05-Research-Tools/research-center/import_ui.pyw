"""投研中心本地记录包导入器；只读取用户选择的文件，不读取浏览器缓存。"""
from tkinter import Tk,filedialog,messagebox
from pathlib import Path
import sys
from center import apply_file
root=Tk();root.withdraw()
file=sys.argv[1] if len(sys.argv)>1 else filedialog.askopenfilename(title='选择 research-1 研究记录包',filetypes=[('研究记录包 JSON','*.json')])
if file and messagebox.askokcancel('投研中心','先备份，再将下列文件追加到本地账本：\n'+Path(file).name+'\n已有事件不覆盖。'):
    try:
        n,old=apply_file(file)
        messagebox.showinfo('已完成',f'新增 {n} 条。请刷新投研中心页面查看。\n更新前备份：{old.name}')
    except Exception as e:messagebox.showerror('操作未正常完成','校验错误时整批回滚；若只是导出失败，请关闭占用文件后重试，重复导入不重复计数。\n'+str(e))
root.destroy()
