
const ID = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1];
const matmul = (a,b) => ID.map((_,i) => {
  const c=i>>2,r=i&3;
  return a[r]*b[c*4]+a[4+r]*b[c*4+1]+a[8+r]*b[c*4+2]+a[12+r]*b[c*4+3];
});
function nodeMat(n) {
  if(n.matrix) return n.matrix;
  const [x,y,z,w]=n.rotation||[0,0,0,1], [sx,sy,sz]=n.scale||[1,1,1];
  const [tx,ty,tz]=n.translation||[0,0,0];
  return [(1-2*(y*y+z*z))*sx,2*(x*y+z*w)*sx,2*(x*z-y*w)*sx,0,
    2*(x*y-z*w)*sy,(1-2*(x*x+z*z))*sy,2*(y*z+x*w)*sy,0,
    2*(x*z+y*w)*sz,2*(y*z-x*w)*sz,(1-2*(x*x+y*y))*sz,0,tx,ty,tz,1];
}

function decodeModel(base64) {
  const fail=reason=>{throw Error(reason+'，请在原生工具中打开。');};
  if(typeof base64!=='string' || base64.length>Math.ceil(8*1024*1024/3)*4) fail('GLB 超出预览上限');
  const raw=Uint8Array.from(atob(base64),c=>c.charCodeAt(0)), v=new DataView(raw.buffer);
  if(raw.length<28 || v.getUint32(0,true)!==0x46546c67 || v.getUint32(4,true)!==2 ||
    v.getUint32(8,true)!==raw.length) fail('文件不是有效的 GLB 2.0');
  const length=v.getUint32(12,true), bin=20+length;
  if(length>1024*1024 || bin+8>raw.length || v.getUint32(16,true)!==0x4e4f534a ||
    v.getUint32(bin+4,true)!==0x004e4942 || v.getUint32(bin,true)!==raw.length-bin-8)
    fail('GLB 缺少受支持的内嵌数据');
  const g=JSON.parse(new TextDecoder().decode(raw.subarray(20,bin)));
  const offset=bin+8, bufferSize=g.buffers?.[0]?.byteLength;
  if(g.buffers?.length!==1 || g.buffers[0].uri!==undefined ||
    !Number.isSafeInteger(bufferSize) || bufferSize<1 || bufferSize>raw.length-offset ||
    (g.images||[]).some(img=>img.uri!==undefined) || (g.extensionsRequired||[]).length ||
    (g.animations||[]).length || (g.skins||[]).length) fail('仅支持无外部依赖、无压缩和无动画的静态 GLB');
  function accessor(index,isPos) {
    const a=g.accessors?.[index], bv=g.bufferViews?.[a?.bufferView];
    const bytes=({5121:1,5123:2,5125:4,5126:4})[a?.componentType];
    if(!bv || bv.buffer!==0 || !bytes || a.sparse || a.normalized ||
      (isPos ? a.type!=='VEC3'||a.componentType!==5126 : a.type!=='SCALAR'||a.componentType===5126))
      fail('GLB 顶点或索引格式不受支持');
    const width=isPos?12:bytes, stride=bv.byteStride??width, begin=bv.byteOffset??0, start=a.byteOffset??0;
    const ints=[begin,start,stride,bv.byteLength,a.count];
    if(!ints.every(Number.isSafeInteger) || ints.some(x=>x<0) || stride<width ||
      a.count<1 || a.count>450000 || begin+bv.byteLength>bufferSize ||
      start+(a.count-1)*stride+width>bv.byteLength) fail('GLB 缓冲区声明无效');
    const read=(i)=>{
      if(!Number.isInteger(i)||i<0||i>=a.count) fail('GLB 顶点索引超界');
      const p=offset+begin+start+i*stride;
      if(isPos)return [v.getFloat32(p,true),v.getFloat32(p+4,true),v.getFloat32(p+8,true)];
      return bytes===1?v.getUint8(p):bytes===2?v.getUint16(p,true):v.getUint32(p,true);
    };
    return {count:a.count,read};
  }
  const scene=g.scenes?.[g.scene??0]?.nodes;
  if(!Array.isArray(scene))fail('GLB 没有可预览场景');
  const vertices=[], lo=[Infinity,Infinity,Infinity], hi=[-Infinity,-Infinity,-Infinity];
  let visits=0;
  function walk(index,parentMatrix,path) {
    const n=g.nodes?.[index];
    if(!n || path.includes(index) || path.length>64 || ++visits>3000)fail('GLB 场景层级无效或过大');
    const m=matmul(parentMatrix,nodeMat(n));
    if(!m.every(Number.isFinite))fail('GLB 节点变换无效');
    if(n.skin!==undefined || n.weights?.length)fail('GLB 包含绑定或变形目标');
    const mesh=g.meshes?.[n.mesh];
    if(n.mesh!==undefined && !mesh)fail('GLB 网格引用无效');
    for(const primitive of mesh?.primitives||[]){
      if((primitive.mode??4)!==4 || primitive.targets?.length ||
         primitive.extensions?.KHR_draco_mesh_compression || primitive.extensions?.EXT_meshopt_compression)
        fail('仅支持静态三角网格');
      const p=accessor(primitive.attributes?.POSITION,true);
      const ix=primitive.indices===undefined?{count:p.count,read:i=>i}:accessor(primitive.indices,false);
      if(ix.count%3 || vertices.length/6+ix.count>450000)fail('网格超出预览上限（15 万三角面）');
      const point=i=>{const [x,y,z]=p.read(ix.read(i));
        return [m[0]*x+m[4]*y+m[8]*z+m[12],m[1]*x+m[5]*y+m[9]*z+m[13],m[2]*x+m[6]*y+m[10]*z+m[14]];};
      for(let i=0;i<ix.count;i+=3){
        const a=point(i),b=point(i+1),c=point(i+2);
        const u=b.map((x,j)=>x-a[j]),q=c.map((x,j)=>x-a[j]);
        const normal=[u[1]*q[2]-u[2]*q[1],u[2]*q[0]-u[0]*q[2],u[0]*q[1]-u[1]*q[0]];
        const norm=Math.hypot(...normal)||1;
        for(const pt of [a,b,c]){
          if(!pt.every(Number.isFinite))fail('网格坐标无效');
          for(let j=0;j<3;j++){lo[j]=Math.min(lo[j],pt[j]);hi[j]=Math.max(hi[j],pt[j]);}
          vertices.push(...pt,...normal.map(n=>n/norm));
        }
      }
    }
    for(const child of n.children||[])walk(child,m,[...path,index]);
  }
  for(const n of scene)walk(n,ID,[]);
  const radius=Math.hypot(...lo.map((p,i)=>(hi[i]-p)/2));
  if(!vertices.length || !Number.isFinite(radius) || radius<=0)fail('GLB 没有可显示的几何');
  const center=lo.map((p,i)=>p+(hi[i]-p)/2);
  for(let i=0;i<vertices.length;i+=6)
    for(let j=0;j<3;j++)vertices[i+j]=(vertices[i+j]-center[j])/radius;
  return new Float32Array(vertices);
}

function mountModel(canvas, vertices) {
  const gl=canvas.getContext('webgl',{antialias:true,alpha:false});
  if(!gl)throw Error('当前宿主没有可用的 WebGL');
  function shader(type,src) {
    const s=gl.createShader(type); gl.shaderSource(s,src); gl.compileShader(s);
    if(!gl.getShaderParameter(s,gl.COMPILE_STATUS))throw Error('无法创建预览着色器');
    return s;
  }
  const program=gl.createProgram();
  gl.attachShader(program,shader(gl.VERTEX_SHADER,`
    attribute vec3 p,n; varying vec3 light;
    uniform vec2 angles, size; uniform float zoom;
    vec3 turn(vec3 v) {
      float c=cos(angles.x),s=sin(angles.x),a=cos(angles.y),b=sin(angles.y);
      vec3 q=vec3(c*v.x+s*v.z,v.y,-s*v.x+c*v.z);
      return vec3(q.x,a*q.y-b*q.z,b*q.y+a*q.z);
    }
    void main(){
      vec3 q=turn(p);
      gl_Position=vec4(q.xy*size*zoom*.88,-q.z*.45,1.);
      light=turn(n);
    }`));
  gl.attachShader(program,shader(gl.FRAGMENT_SHADER,`
    precision mediump float; varying vec3 light;
    void main(){
      float d=.34+.63*max(0.,dot(normalize(gl_FrontFacing?light:-light),normalize(vec3(-.35,.55,1.))));
      gl_FragColor=vec4(vec3(.56,.78,.82)*d,1.);
    }`));
  gl.linkProgram(program);
  if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error('无法初始化模型预览');
  gl.useProgram(program);
  const buffer=gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
  gl.bufferData(gl.ARRAY_BUFFER,vertices,gl.STATIC_DRAW);
  for(const [name,at] of [['p',0],['n',12]]){
    const i=gl.getAttribLocation(program,name);gl.enableVertexAttribArray(i);
    gl.vertexAttribPointer(i,3,gl.FLOAT,false,24,at);
  }
  const angles=gl.getUniformLocation(program,'angles'),size=gl.getUniformLocation(program,'size'),
    zoomUniform=gl.getUniformLocation(program,'zoom');
  gl.clearColor(.055,.08,.12,1);
  gl.enable(gl.DEPTH_TEST);
  let yaw=.45,pitch=-.25,zoom=1,drag=null;
  const paint=()=>{
    if(!canvas.isConnected)return;
    const dpr=Math.min(canvas.ownerDocument.defaultView?.devicePixelRatio||1,2), w=Math.max(1,Math.round(canvas.clientWidth*dpr)),
      h=Math.max(1,Math.round(canvas.clientHeight*dpr));
    if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h;}
    gl.viewport(0,0,w,h);
    gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
    gl.uniform2f(angles,yaw,pitch);gl.uniform2f(size,Math.min(1,h/w),Math.min(1,w/h));
    gl.uniform1f(zoomUniform,zoom);
    gl.drawArrays(gl.TRIANGLES,0,vertices.length/6);
  };
  function turn(dx,dy){yaw+=dx;pitch=Math.max(-1.55,Math.min(1.55,pitch+dy));paint();}
  function scale(by){zoom=Math.max(.25,Math.min(4,zoom*by));paint();}
  function reset(){yaw=.45;pitch=-.25;zoom=1;paint();}
  canvas.onpointerdown=e=>{canvas.setPointerCapture(e.pointerId);drag=[e.clientX,e.clientY];};
  canvas.onpointermove=e=>{if(!drag)return;turn((e.clientX-drag[0])*.012,(e.clientY-drag[1])*.012);drag=[e.clientX,e.clientY];};
  canvas.onlostpointercapture=()=>{drag=null;};
  canvas.addEventListener('wheel',e=>{e.preventDefault();scale(e.deltaY>0?.9:1.1);},{passive:false});
  canvas.onkeydown=e=>{
    const actions={ArrowLeft:()=>turn(-.15,0),ArrowRight:()=>turn(.15,0),ArrowUp:()=>turn(0,-.15),ArrowDown:()=>turn(0,.15),
      '+':()=>scale(1.15),'-':()=>scale(1/1.15),Home:reset};
    if(actions[e.key]){e.preventDefault();actions[e.key]();}
  };
  const resize=new ResizeObserver(()=>{if(canvas.isConnected)paint();else resize.disconnect();});
  resize.observe(canvas);
  paint();
  return {scale,reset};
}

function render(container,{files,focus},{add,click,file,preview}) {
  if(!focus){
    const card=add(container,'article');
    add(card,'strong','3D 网格与贴图文件');
    for(const item of files)file(card,item);
    return;
  }
  const stage=add(container,'div',undefined,'static-model-stage');
  const controls=add(stage,'div',undefined,'row');
  const info=add(stage,'p','正在读取已发布模型…','muted');
  const load=async()=>{
    const data=await preview(files[0]);
    if(!stage.isConnected)return;
    if(!data.model){info.textContent=data.info||'该文件没有可交互预览。';return;}
    const verts=decodeModel(data.model);
    const canvas=add(stage,'canvas');
    canvas.tabIndex=0;
    canvas.setAttribute('aria-label','三维模型；拖动或方向键旋转，滚轮或加减键缩放');
    let ctrl;
    try{ctrl=mountModel(canvas,verts);}catch(e){canvas.remove();throw e;}
    info.textContent='几何预览（不显示材质贴图） · '+(verts.length/18).toLocaleString()+' 三角面 · 拖动旋转，滚轮缩放';
    click(controls,'缩小模型',()=>ctrl.scale(1/1.2));
    click(controls,'放大模型',()=>ctrl.scale(1.2));
    click(controls,'重置视角',ctrl.reset);
  };
  load().catch(e=>{info.textContent='无法预览：'+e.message;});
}
