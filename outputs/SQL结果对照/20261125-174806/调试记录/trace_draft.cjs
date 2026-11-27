const fs=require('fs'),path=require('path');
const llm=require(path.join(process.env.GENERATOR_ROOT,'dist/generations/gen2/llm'));
const impl=llm.callLlmJson; let n=0;
llm.callLlmJson=async(...a)=>{const r=await impl(...a); if(r?.sql)fs.writeFileSync(path.join(__dirname, process.argv[2]+'-draft-'+(++n)+'.sql'),r.sql);return r;};
const {BASE,makeProviders}=require(path.join(process.env.GENERATOR_ROOT,'bin/sql.cjs'));
const {reviewedContext,generateReviewed}=require(path.join(BASE,'bin/reviewed-report.cjs'));
const plan=JSON.parse(fs.readFileSync(path.join(__dirname,process.argv[2]+'-plan.json'))),root=path.join(BASE,'.database-sql'), dataset=JSON.parse(fs.readFileSync(path.join(root,'cli-state.json'))).dataset,c=reviewedContext(BASE,root,dataset,plan,'mysql');
generateReviewed(c,plan,makeProviders(path.join(BASE,'config.qa.json')).resolve('reportprep-deepseek')).then(r=>console.log(r.status,r.message)).catch(e=>console.error(e.message));
