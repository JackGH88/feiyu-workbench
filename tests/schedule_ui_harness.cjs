const vm=require('node:vm');
function element(){return {hidden:false,checked:false,dataset:{},textContent:'',children:[],style:{setProperty(){}},classList:{toggle(){}},setAttribute(){},append(...nodes){this.children.push(...nodes)},replaceChildren(...nodes){this.children=nodes},querySelector(selector){this.queries??={};return this.queries[selector]??=element()},closest(){return this},before(){},after(){},showModal(){},close(){},focus(){}}}
function install(c,source){
 c.document??={createElement:()=>element()};c.root??={};c.root.querySelector??=()=>({classList:{toggle(){}}});
 const start=source.indexOf('function schedulePresentation('),end=source.indexOf('\n}\n',start)+2;
 vm.runInContext(source.slice(start,end),c);
}
module.exports={element,install};
