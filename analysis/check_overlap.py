# 使い方: uv run --with pandas --with matplotlib python analysis/check_overlap.py
# book_figures_v2.py を実行し、保存する直前に各図の重なりを数えて表示する
# book_figures_v2 の各図で、文字どうし・文字と描画要素の重なりを数える
import sys, runpy
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.text import Text, Annotation
from matplotlib.patches import Rectangle
from matplotlib.lines import Line2D
from matplotlib.collections import PolyCollection
orig=plt.Figure.savefig
def check(fig,*a,**k):
    fig.canvas.draw(); r=fig.canvas.get_renderer()
    texts=[t for t in fig.findobj(Text) if t.get_visible() and t.get_text().strip()]
    boxes=[]
    for t in texts:
        bb=t.get_bbox_patch().get_window_extent(r) if t.get_bbox_patch() else t.get_window_extent(r)
        boxes.append((t.get_text().replace('\n','/')[:25],bb))
    name=str(a[0]).split('/')[-1]; n=0
    for i in range(len(boxes)):
        for j in range(i+1,len(boxes)):
            if boxes[i][1].overlaps(boxes[j][1]): print(name,'TEXT×TEXT',boxes[i][0],'|',boxes[j][0]); n+=1
    ax=fig.axes[0]
    for lbl,bb in boxes:
        for ln in ax.get_lines():
            xy=ax.transData.transform(ln.get_xydata())
            import numpy as np
            # 線分を細かく刻んで判定
            for (x0,y0),(x1,y1) in zip(xy[:-1],xy[1:]):
                for s in np.linspace(0,1,40):
                    x,y=x0+(x1-x0)*s,y0+(y1-y0)*s
                    if bb.x0<x<bb.x1 and bb.y0<y<bb.y1: print(name,'TEXT×LINE',lbl); n+=1; break
                else: continue
                break
        for p in ax.patches:
            if isinstance(p,Rectangle) and p.get_height()>0 and p.get_width()>0:
                pb=p.get_window_extent(r)
                if pb.width<fig.bbox.width*0.9 and bb.overlaps(pb) and p.get_facecolor()[:3]!=(1,1,1): print(name,'TEXT×BAR',lbl); n+=1; break
    print(name,'issues',n)
    return orig(fig,*a,**k)
plt.Figure.savefig=check
sys.argv=['x','2026-12-13','2026-12-27']
runpy.run_path(str(__import__('pathlib').Path(__file__).with_name('book_figures_v2.py')),run_name='__main__')
