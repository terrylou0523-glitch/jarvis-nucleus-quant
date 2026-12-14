#include <bits/stdc++.h>
using namespace std;
vector<string_view> fields(string& s){
  vector<string_view> out; out.reserve(16);
  size_t i=0,j;
  while((j=s.find('\t',i))!=string::npos){
    out.emplace_back(s.data()+i,j-i); i=j+1;
  }
  out.emplace_back(s.data()+i,s.size()-i);
  return out;
}
int main(int argc,char** argv){
  cin.tie(nullptr); ios_base::sync_with_stdio(false);
  string s; getline(cin,s);
  auto f=fields(s); map<string,int> ix;
  for(int k=0;k<f.size();k++) ix[string(f[k])]=k;
  const int a=ix.at("ACCESSION_NUMBER"), c=ix.at("CUSIP"), q=ix.at("SSHPRNAMT"), t=ix.at("SSHPRNAMTTYPE"), p=ix.at("PUTCALL");
  unordered_map<string,vector<string>> holdings;
  long lines=0,bad=0;
  while(getline(cin,s)){
    lines++;auto f=fields(s);if(f.size()!=ix.size()){bad++;continue;}
    if(f[t]!="SH" || f[p]!="" || f[c].size()!=9 || f[q].empty() || atof(f[q].data())<=0) continue;
    holdings[string(f[a])].emplace_back(f[c]);
  }
  if(bad>lines/1000||lines<10000) return 3;
  for(auto &[k,list]:holdings){
    sort(list.begin(),list.end());list.erase(unique(list.begin(),list.end()),list.end());
    cout<<k;
    for(auto& id:list) cout<<' '<<id;
    cout<<'\n';
  }
  cerr<<"lines="<<lines<<" malformed="<<bad<<" valid accession count="<<holdings.size()<<endl;
}
