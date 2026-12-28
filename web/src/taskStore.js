// Keep the list small. Only opening a version reads its image or answers.
function connect() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open('med-evidence-tasks', 1)
    req.onupgradeneeded = () => {
      req.result.createObjectStore('tasks', {keyPath:'id'})
      req.result.createObjectStore('versions')
    }
    req.onerror = () => reject(req.error)
    req.onsuccess = () => resolve(req.result)
  })
}

async function transaction(mode, action) {
  const db = await connect()
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(['tasks', 'versions'], mode)
      let result
      tx.oncomplete = () => resolve(result)
      tx.onabort = () => reject(tx.error)
      action(tx.objectStore('tasks'), tx.objectStore('versions'), value => { result = value })
    })
  } finally {
    db.close()
  }
}

export function listTasks() {
  return transaction('readonly', (tasks, _, done) => {
    const req = tasks.getAll()
    req.onsuccess = () => done(req.result.sort((a,b) => b.updated - a.updated))
  })
}

export function readVersion(id, number) {
  return transaction('readonly', (_, versions, done) => {
    const req = versions.get([id, number])
    req.onsuccess = () => done(req.result)
  })
}

export function saveVersion({id, kind, title, note, parent, summary, data}) {
  return transaction('readwrite', (tasks, versions, done) => {
    const req = tasks.get(id)
    req.onsuccess = () => {
      // A deleted task must never inherit a stale version reference from an open tab.
      const task = req.result || {id:crypto.randomUUID(), kind, title, history:[]}
      const number = task.history.length + 1
      task.updated = Date.now()
      task.history.push({number, parent:req.result ? parent : null, note, summary, time:task.updated})
      versions.add(data, [task.id, number])
      tasks.put(task)
      done({id:task.id, title:task.title, number})
    }
  })
}

export function selectVersion(id, number) {
  return transaction('readwrite', (tasks, _, done) => {
    const req = tasks.get(id)
    req.onsuccess = () => {
      if (req.result?.history.some(v => v.number === number)) {
        tasks.put({...req.result, selected:number})
        done(true)
      }
    }
  })
}

export function deleteTask(id) {
  return transaction('readwrite', (tasks, versions) => {
    tasks.delete(id)
    versions.delete(IDBKeyRange.bound([id, 1], [id, Infinity]))
  })
}

// Read and append within one transaction so tabs cannot duplicate the same run.
export async function saveCaseVersion(data, meta, baseSignature) {
  const saved=await transaction('readwrite', (tasks, versions, done) => {
    const req = tasks.getAll()
    req.onsuccess = () => {
      const task = req.result.find(t=>t.kind==='case' && t.caseNumber===meta.caseNumber) ||
        {id:crypto.randomUUID(),kind:'case',caseNumber:meta.caseNumber,title:meta.caseNumber,history:[]}
      const duplicate = task.history.find(v=>v.room===meta.room)
      if (duplicate) {
        const key=[task.id,duplicate.number]
        const old=versions.get(key)
        old.onsuccess=()=>{
          if (old.result?.signature===data.signature) return done(duplicate.number)
          // Prevent another tab with an older copy from overwriting saved questions.
          if (!baseSignature || old.result?.signature!==baseSignature) return done(null)
          task.updated=Date.now()
          duplicate.time=task.updated
          versions.put(data,key)
          tasks.put(task)
          done(duplicate.number)
        }
        return
      }
      const number = task.history.length+1
      task.updated = Date.now()
      task.history.push({...meta,number,time:task.updated})
      // An older draft can also be saved after a newer one.
      for (const v of task.history) v.parent = task.history.find(p=>p.room===v.parentRoom)?.number
      versions.add(data,[task.id,number])
      tasks.put(task)
      done(number)
    }
  })
  if (!saved) throw new Error('该版本已在其他页面更新。请先在任务历史中查看最新记录。')
  return saved
}
